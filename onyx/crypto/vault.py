"""Aegis Seal v2 master vault envelope and legacy v0.1 migration.

Aegis Seal v2 seals the master vault payload with a 32-byte key derived from
the passphrase using Argon2id (m=65536 KiB, t=3, p=4, 16-byte random salt),
then encrypts the canonical JSON payload with AES-256-GCM (random 12-byte
nonce, 16-byte tag). Vault envelopes store the non-secret session id
``sid`` in the outer header and bind it into the associated data; generic
payload envelopes may omit it. The base versioned associated data is
``b"onyx:aegis-seal:v2"``. All parsing is fail-closed: unknown versions,
algorithms, KDF parameters, or unexpected fields are rejected.

Legacy v0.1 envelopes (``version: 1``,
``type: "dual-key-sealed-capability"``, ``seal: "scrypt-aes256gcm-v1"``) are
never accepted as v2 vaults and are never auto-downgraded. They may only be
migrated explicitly with :func:`migrate_legacy_v1_file`, using an allowlist of
legacy scrypt parameters. Passphrases and raw key material never appear in
envelopes, error messages, or reprs; mutable byte buffers holding derived keys
or decrypted payloads are wiped where practical.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from argon2.low_level import Type as Argon2Type
from argon2.low_level import hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VAULT_VERSION = 2
VAULT_TYPE = "onyx-aegis-seal-master"
VAULT_SEAL = "argon2id-aes256gcm-v2"
VAULT_AAD = b"onyx:aegis-seal:v2"

ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST = 65536
ARGON2_PARALLELISM = 4
ARGON2_HASH_LEN = 32
ARGON2_TYPE = "ID"
ARGON2_VERSION = 19

SALT_BYTES = 16
NONCE_BYTES = 12
GCM_TAG_BYTES = 16
K_MASTER_BYTES = 32

LEGACY_VERSION = 1
LEGACY_TYPE = "dual-key-sealed-capability"
LEGACY_SEAL = "scrypt-aes256gcm-v1"
LEGACY_AAD = b"dual-key:aegis-seal:v1"
LEGACY_SALT_BYTES = 16
LEGACY_NONCE_BYTES = 12

# Explicit allowlist: (n, r, p, dklen, maxmem used for derivation)
LEGACY_SCRYPT_ALLOWLIST: tuple[tuple[int, int, int, int, int], ...] = (
    (2**15, 8, 1, 32, 64 * 1024 * 1024),
    (2**17, 8, 1, 32, 256 * 1024 * 1024),
)

_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_SID_RE = re.compile(r"^[\x21-\x7e]{1,128}$")

_TOP_KEYS = frozenset({"version", "type", "seal", "sid", "kdf", "cipher"})
_TOP_KEYS_NO_SID = frozenset({"version", "type", "seal", "kdf", "cipher"})
_KDF_KEYS = frozenset(
    {
        "name",
        "salt",
        "time_cost",
        "memory_cost",
        "parallelism",
        "hash_len",
        "type",
        "version",
    }
)
_CIPHER_KEYS = frozenset({"name", "nonce", "ciphertext"})
_PAYLOAD_KEYS = frozenset({"v", "sid", "k_master", "created_utc"})
_LEGACY_TOP_KEYS = _TOP_KEYS_NO_SID
_LEGACY_KDF_KEYS = frozenset({"name", "salt", "n", "r", "p", "dklen"})
_LEGACY_CIPHER_KEYS = _CIPHER_KEYS


class VaultError(Exception):
    """Base error for Aegis Seal v2 vault operations."""


class VaultAuthenticationError(VaultError):
    """Generic authentication failure (wrong passphrase or tampered vault)."""


class VaultFormatError(VaultError):
    """Malformed, unsupported, legacy, or plaintext vault input."""


class VaultMigrationError(VaultError):
    """Legacy v0.1 source cannot be migrated."""


@dataclass(frozen=True)
class VaultContents:
    sid: str
    k_master: bytes = field(repr=False)
    created_utc: str


def _wipe(buf: bytearray) -> None:
    for index in range(len(buf)):
        buf[index] = 0


def _is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_passphrase(passphrase: Any) -> str:
    if not isinstance(passphrase, str) or not passphrase:
        raise VaultError("a non-empty passphrase is required")
    return passphrase


def _require_exact_keys(
    mapping: dict[str, Any],
    expected: frozenset[str],
    label: str,
    error_cls: type[Exception],
) -> None:
    keys = set(mapping.keys())
    if keys != set(expected):
        missing = sorted(set(expected) - keys)
        extra = sorted(keys - set(expected))
        parts = []
        if missing:
            parts.append("missing " + ", ".join(missing))
        if extra:
            parts.append("unexpected " + ", ".join(extra))
        raise error_cls(f"{label} has invalid fields ({'; '.join(parts)})")


def _b64encode(data: bytes | bytearray) -> str:
    return base64.b64encode(bytes(data)).decode("ascii")


def _b64decode(
    value: Any, label: str, error_cls: type[Exception] = VaultFormatError
) -> bytes:
    if not isinstance(value, str) or not value:
        raise error_cls(f"field {label} must be non-empty base64")
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise error_cls(f"field {label} is not valid base64") from exc


class _DuplicateKeyError(ValueError):
    pass


def _loads_strict(text: str) -> Any:
    def _hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise _DuplicateKeyError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(text, object_pairs_hook=_hook)


def _validate_sid(sid: Any, error_cls: type[Exception] = VaultFormatError) -> str:
    if not isinstance(sid, str) or not _SID_RE.fullmatch(sid):
        raise error_cls("vault sid must be a short printable identifier")
    return sid


def _aad_for_sid(sid: str | None) -> bytes:
    if sid is None:
        return VAULT_AAD
    return VAULT_AAD + b":sid=" + sid.encode("ascii")


def _validate_created_utc(
    created_utc: Any, error_cls: type[Exception] = VaultFormatError
) -> str:
    if not isinstance(created_utc, str) or not _UTC_RE.fullmatch(created_utc):
        raise error_cls("vault created_utc must be a UTC timestamp ending in Z")
    try:
        datetime.strptime(created_utc, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise error_cls("vault created_utc is not a valid timestamp") from exc
    return created_utc


def _format_created_utc(value: datetime | None) -> str:
    if value is None:
        moment = datetime.now(timezone.utc)
    else:
        if not isinstance(value, datetime):
            raise VaultError("created_utc must be a datetime or None")
        if value.tzinfo is None:
            moment = value.replace(tzinfo=timezone.utc)
        else:
            moment = value.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_k_master(
    k_master: Any, error_cls: type[Exception] = VaultFormatError
) -> bytes:
    if not isinstance(k_master, (bytes, bytearray)) or len(k_master) != K_MASTER_BYTES:
        raise error_cls("k_master must be exactly 32 bytes")
    return bytes(k_master)


def _build_vault_payload(contents: VaultContents) -> bytearray:
    payload = {
        "v": VAULT_VERSION,
        "sid": contents.sid,
        "k_master": _b64encode(contents.k_master),
        "created_utc": contents.created_utc,
    }
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    # Copy into a mutable buffer owned by the caller so it can be wiped.
    return bytearray(raw)


def _parse_vault_payload(payload: bytes | bytearray) -> VaultContents:
    try:
        text = bytes(payload).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VaultFormatError("vault payload is not valid UTF-8") from exc
    try:
        data = _loads_strict(text)
    except (json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise VaultFormatError("vault payload is not valid JSON") from exc
    if not isinstance(data, dict):
        raise VaultFormatError("vault payload must be a JSON object")
    _require_exact_keys(data, _PAYLOAD_KEYS, "vault payload", VaultFormatError)
    if not _is_exact_int(data.get("v")) or data.get("v") != VAULT_VERSION:
        raise VaultFormatError("vault payload version is not supported")
    sid = _validate_sid(data.get("sid"))
    k_master = _b64decode(data.get("k_master"), "payload.k_master")
    if len(k_master) != K_MASTER_BYTES:
        raise VaultFormatError("vault payload k_master has an invalid length")
    created_utc = _validate_created_utc(data.get("created_utc"))
    return VaultContents(sid=sid, k_master=k_master, created_utc=created_utc)


def _derive_argon2id(passphrase: str, salt: bytes) -> bytearray:
    secret = passphrase.encode("utf-8")
    raw = hash_secret_raw(
        secret=secret,
        salt=salt,
        time_cost=ARGON2_TIME_COST,
        memory_cost=ARGON2_MEMORY_COST,
        parallelism=ARGON2_PARALLELISM,
        hash_len=ARGON2_HASH_LEN,
        type=Argon2Type.ID,
        version=ARGON2_VERSION,
    )
    return bytearray(raw)


def _validate_envelope_v2(
    envelope: Any, *, require_sid: bool = False
) -> tuple[bytes, bytes, bytes, str | None]:
    if not isinstance(envelope, dict):
        raise VaultFormatError("vault envelope must be a JSON object")
    version = envelope.get("version")
    if not _is_exact_int(version) or version != VAULT_VERSION:
        raise VaultFormatError(
            "unsupported vault envelope version; only v2 is accepted "
            "(legacy v1 requires explicit migration; plaintext is rejected)"
        )
    keys = set(envelope.keys())
    if keys == set(_TOP_KEYS):
        outer_sid: str | None = _validate_sid(envelope.get("sid"))
    elif keys == set(_TOP_KEYS_NO_SID):
        if require_sid:
            raise VaultFormatError("vault envelope is missing sid")
        outer_sid = None
    else:
        _require_exact_keys(envelope, _TOP_KEYS, "vault envelope", VaultFormatError)
        raise AssertionError("unreachable")
    if envelope.get("type") != VAULT_TYPE:
        raise VaultFormatError("vault envelope type is not recognized")
    if envelope.get("seal") != VAULT_SEAL:
        raise VaultFormatError("vault envelope seal algorithm is not recognized")

    kdf = envelope.get("kdf")
    if not isinstance(kdf, dict):
        raise VaultFormatError("vault envelope kdf must be an object")
    _require_exact_keys(kdf, _KDF_KEYS, "vault envelope kdf", VaultFormatError)
    if kdf.get("name") != "argon2id":
        raise VaultFormatError("vault envelope kdf must be argon2id")
    for key, expected in (
        ("time_cost", ARGON2_TIME_COST),
        ("memory_cost", ARGON2_MEMORY_COST),
        ("parallelism", ARGON2_PARALLELISM),
        ("hash_len", ARGON2_HASH_LEN),
        ("version", ARGON2_VERSION),
    ):
        value = kdf.get(key)
        if not _is_exact_int(value) or value != expected:
            raise VaultFormatError(f"unsupported argon2id parameter {key}")
    if kdf.get("type") != ARGON2_TYPE:
        raise VaultFormatError("vault envelope argon2id type must be ID")
    salt = _b64decode(kdf.get("salt"), "kdf.salt")
    if len(salt) != SALT_BYTES:
        raise VaultFormatError("vault envelope salt has an invalid length")

    cipher = envelope.get("cipher")
    if not isinstance(cipher, dict):
        raise VaultFormatError("vault envelope cipher must be an object")
    _require_exact_keys(cipher, _CIPHER_KEYS, "vault envelope cipher", VaultFormatError)
    if cipher.get("name") != "AES-256-GCM":
        raise VaultFormatError("vault envelope cipher must be AES-256-GCM")
    nonce = _b64decode(cipher.get("nonce"), "cipher.nonce")
    if len(nonce) != NONCE_BYTES:
        raise VaultFormatError("vault envelope nonce has an invalid length")
    ciphertext = _b64decode(cipher.get("ciphertext"), "cipher.ciphertext")
    if len(ciphertext) < GCM_TAG_BYTES:
        raise VaultFormatError("vault envelope ciphertext is too short")
    return salt, nonce, ciphertext, outer_sid


def seal_payload_v2(
    payload: bytes | bytearray,
    passphrase: str,
    *,
    sid: str | None = None,
) -> dict[str, Any]:
    """Seal arbitrary payload bytes in a v2 Argon2id + AES-256-GCM envelope.

    When ``sid`` is provided it is validated, stored as non-secret outer
    metadata, and bound into the AEAD associated data. Vault envelopes always
    include ``sid``; generic payload callers may omit it.
    """
    secret = _require_passphrase(passphrase)
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("payload must be bytes")
    sid_value = None if sid is None else _validate_sid(sid, VaultFormatError)
    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    key = _derive_argon2id(secret, salt)
    try:
        ciphertext = AESGCM(key).encrypt(nonce, payload, _aad_for_sid(sid_value))
    finally:
        _wipe(key)
    envelope: dict[str, Any] = {
        "version": VAULT_VERSION,
        "type": VAULT_TYPE,
        "seal": VAULT_SEAL,
        "kdf": {
            "name": "argon2id",
            "salt": _b64encode(salt),
            "time_cost": ARGON2_TIME_COST,
            "memory_cost": ARGON2_MEMORY_COST,
            "parallelism": ARGON2_PARALLELISM,
            "hash_len": ARGON2_HASH_LEN,
            "type": ARGON2_TYPE,
            "version": ARGON2_VERSION,
        },
        "cipher": {
            "name": "AES-256-GCM",
            "nonce": _b64encode(nonce),
            "ciphertext": _b64encode(ciphertext),
        },
    }
    if sid_value is not None:
        envelope["sid"] = sid_value
    return envelope


def _decrypt_v2(
    envelope: Any, passphrase: str, *, require_sid: bool = False
) -> tuple[bytes, str | None]:
    salt, nonce, ciphertext, outer_sid = _validate_envelope_v2(
        envelope, require_sid=require_sid
    )
    key = _derive_argon2id(passphrase, salt)
    try:
        try:
            plaintext = AESGCM(key).decrypt(
                nonce, ciphertext, _aad_for_sid(outer_sid)
            )
        except InvalidTag as exc:
            raise VaultAuthenticationError(
                "vault authentication failed: invalid passphrase or corrupted envelope"
            ) from exc
    finally:
        _wipe(key)
    return plaintext, outer_sid


def unseal_payload_v2(envelope: Any, passphrase: str) -> bytes:
    """Validate and unseal a v2 envelope, returning the raw payload bytes."""
    secret = _require_passphrase(passphrase)
    plaintext, _outer_sid = _decrypt_v2(envelope, secret)
    return plaintext


def _create_contents(
    passphrase: str,
    k_master: bytes | None,
    sid: str | None,
    created_utc: datetime | None,
) -> tuple[VaultContents, bytearray, dict[str, Any]]:
    _require_passphrase(passphrase)
    if k_master is None:
        master = secrets.token_bytes(K_MASTER_BYTES)
    else:
        master = _validate_k_master(k_master, VaultError)
    if sid is None:
        sid_value = secrets.token_hex(8)
    else:
        sid_value = _validate_sid(sid, VaultError)
    created = _validate_created_utc(
        _format_created_utc(created_utc), VaultFormatError
    )
    contents = VaultContents(sid=sid_value, k_master=master, created_utc=created)
    payload = _build_vault_payload(contents)
    try:
        envelope = seal_payload_v2(payload, passphrase, sid=sid_value)
    finally:
        _wipe(payload)
    return contents, payload, envelope


def _write_envelope_atomic(destination: Path, envelope: dict[str, Any]) -> None:
    text = json.dumps(envelope, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp_path: Path | None = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, destination)
        tmp_path = None
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
    except OSError as exc:
        raise VaultError(f"cannot write vault file: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def create_vault(
    path: str | Path,
    passphrase: str,
    *,
    k_master: bytes | None = None,
    sid: str | None = None,
    created_utc: datetime | None = None,
) -> VaultContents:
    """Create a new v2 master vault file atomically and return its contents."""
    _require_passphrase(passphrase)
    contents, _payload, envelope = _create_contents(
        passphrase, k_master, sid, created_utc
    )
    destination = Path(path)
    _write_envelope_atomic(destination, envelope)
    return contents


def _read_envelope_file(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise VaultFormatError(f"cannot read vault file: {exc}") from exc
    try:
        envelope = _loads_strict(raw)
    except (json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise VaultFormatError("vault file is not valid JSON") from exc
    if not isinstance(envelope, dict):
        raise VaultFormatError("vault file must contain a JSON object")
    return envelope


def open_vault(path: str | Path, passphrase: str) -> VaultContents:
    """Open and strictly validate a v2 master vault."""
    secret = _require_passphrase(passphrase)
    envelope = _read_envelope_file(path)
    if envelope.get("type") == LEGACY_TYPE or envelope.get("seal") == LEGACY_SEAL:
        raise VaultFormatError(
            "legacy v1 Aegis Seal envelope is read-only; migrate it explicitly "
            "with migrate_legacy_v1_file() (no automatic fallback)"
        )
    if (
        not _is_exact_int(envelope.get("version"))
        or envelope.get("version") != VAULT_VERSION
        or envelope.get("type") != VAULT_TYPE
        or envelope.get("seal") != VAULT_SEAL
    ):
        raise VaultFormatError(
            "file is not a v2 Aegis Seal envelope; plaintext payloads are "
            "rejected and legacy v1 files must be migrated explicitly"
        )
    plaintext, outer_sid = _decrypt_v2(envelope, secret, require_sid=True)
    payload = bytearray(plaintext)
    try:
        contents = _parse_vault_payload(payload)
    finally:
        _wipe(payload)
    if outer_sid != contents.sid:
        raise VaultFormatError(
            "vault envelope sid does not match the sealed payload sid"
        )
    return contents


def write_vault(
    path: str | Path,
    contents: VaultContents,
    passphrase: str,
    *,
    created_utc: datetime | None = None,
) -> None:
    """Atomically reseal a v2 vault with fresh salt and nonce."""
    secret = _require_passphrase(passphrase)
    if not isinstance(contents, VaultContents):
        raise TypeError("contents must be a VaultContents instance")
    k_master = _validate_k_master(contents.k_master, VaultFormatError)
    sid = _validate_sid(contents.sid, VaultFormatError)
    if created_utc is None:
        created = _validate_created_utc(contents.created_utc, VaultFormatError)
    else:
        created = _validate_created_utc(
            _format_created_utc(created_utc), VaultFormatError
        )
    payload = _build_vault_payload(
        VaultContents(sid=sid, k_master=k_master, created_utc=created)
    )
    try:
        envelope = seal_payload_v2(payload, secret, sid=sid)
    finally:
        _wipe(payload)
    _write_envelope_atomic(Path(path), envelope)


def read_envelope_metadata(path: str | Path) -> dict[str, Any]:
    """Return non-secret header metadata for a v2 vault envelope."""
    envelope = _read_envelope_file(path)
    if envelope.get("type") == LEGACY_TYPE or envelope.get("seal") == LEGACY_SEAL:
        raise VaultFormatError(
            "legacy v1 Aegis Seal envelope is read-only; migrate it explicitly "
            "with migrate_legacy_v1_file()"
        )
    salt, nonce, ciphertext, sid = _validate_envelope_v2(
        envelope, require_sid=True
    )
    return {
        "version": VAULT_VERSION,
        "type": VAULT_TYPE,
        "seal": VAULT_SEAL,
        "sid": sid,
        "kdf": {
            "name": "argon2id",
            "time_cost": ARGON2_TIME_COST,
            "memory_cost": ARGON2_MEMORY_COST,
            "parallelism": ARGON2_PARALLELISM,
            "hash_len": ARGON2_HASH_LEN,
            "type": ARGON2_TYPE,
            "version": ARGON2_VERSION,
            "salt_bytes": len(salt),
        },
        "cipher": {
            "name": "AES-256-GCM",
            "nonce_bytes": len(nonce),
            "ciphertext_bytes": len(ciphertext),
        },
    }


def read_vault_sid(path: str | Path) -> str:
    """Return the non-secret vault sid from a validated v2 envelope."""
    return read_envelope_metadata(path)["sid"]


def _read_legacy_source(
    source_path: str | Path,
) -> tuple[bytes, bytes, bytes, dict[str, int]]:
    file_path = Path(source_path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise VaultMigrationError(f"cannot read legacy source file: {exc}") from exc
    try:
        envelope = _loads_strict(raw)
    except (json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise VaultMigrationError(
            "legacy source is not a valid JSON envelope"
        ) from exc
    if not isinstance(envelope, dict):
        raise VaultMigrationError("legacy source must contain a JSON object")
    if (
        envelope.get("version") == VAULT_VERSION
        or envelope.get("seal") == VAULT_SEAL
        or envelope.get("type") == VAULT_TYPE
    ):
        raise VaultMigrationError(
            "source is already a v2 Aegis Seal envelope; migration is not required"
        )
    if (
        not _is_exact_int(envelope.get("version"))
        or envelope.get("version") != LEGACY_VERSION
        or envelope.get("type") != LEGACY_TYPE
        or envelope.get("seal") != LEGACY_SEAL
    ):
        raise VaultMigrationError(
            "source is not a legacy v1 sealed envelope; plaintext and unknown "
            "formats are rejected"
        )
    _require_exact_keys(
        envelope, _LEGACY_TOP_KEYS, "legacy envelope", VaultMigrationError
    )

    kdf = envelope.get("kdf")
    if not isinstance(kdf, dict):
        raise VaultMigrationError("legacy envelope kdf must be an object")
    _require_exact_keys(kdf, _LEGACY_KDF_KEYS, "legacy envelope kdf", VaultMigrationError)
    if kdf.get("name") != "scrypt":
        raise VaultMigrationError("legacy envelope kdf must be scrypt")
    for key in ("n", "r", "p", "dklen"):
        if not _is_exact_int(kdf.get(key)):
            raise VaultMigrationError(f"legacy scrypt parameter {key} must be an integer")
    n = kdf["n"]
    r = kdf["r"]
    p = kdf["p"]
    dklen = kdf["dklen"]
    allowed: dict[tuple[int, int, int, int], int] = {
        (an, ar, ap, adk): amax for an, ar, ap, adk, amax in LEGACY_SCRYPT_ALLOWLIST
    }
    params = (n, r, p, dklen)
    if params not in allowed:
        raise VaultMigrationError(
            "unsupported legacy scrypt parameters; only allowlisted v0.1 "
            "parameter sets may be migrated"
        )
    maxmem = allowed[params]
    salt = _b64decode(kdf.get("salt"), "legacy kdf.salt", VaultMigrationError)
    if len(salt) != LEGACY_SALT_BYTES:
        raise VaultMigrationError("legacy envelope salt has an invalid length")

    cipher = envelope.get("cipher")
    if not isinstance(cipher, dict):
        raise VaultMigrationError("legacy envelope cipher must be an object")
    _require_exact_keys(
        cipher, _LEGACY_CIPHER_KEYS, "legacy envelope cipher", VaultMigrationError
    )
    if cipher.get("name") != "AES-256-GCM":
        raise VaultMigrationError("legacy envelope cipher must be AES-256-GCM")
    nonce = _b64decode(cipher.get("nonce"), "legacy cipher.nonce", VaultMigrationError)
    if len(nonce) != LEGACY_NONCE_BYTES:
        raise VaultMigrationError("legacy envelope nonce has an invalid length")
    ciphertext = _b64decode(
        cipher.get("ciphertext"), "legacy cipher.ciphertext", VaultMigrationError
    )
    if len(ciphertext) < GCM_TAG_BYTES:
        raise VaultMigrationError("legacy envelope ciphertext is too short")
    legacy_params = {
        "n": n,
        "r": r,
        "p": p,
        "dklen": dklen,
        "maxmem": maxmem,
    }
    return salt, nonce, ciphertext, legacy_params


def _unseal_legacy(
    passphrase: str,
    salt: bytes,
    nonce: bytes,
    ciphertext: bytes,
    params: dict[str, int],
) -> bytearray:
    secret = passphrase.encode("utf-8")
    raw_key = hashlib.scrypt(
        secret,
        salt=salt,
        n=params["n"],
        r=params["r"],
        p=params["p"],
        maxmem=params["maxmem"],
        dklen=params["dklen"],
    )
    key = bytearray(raw_key)
    del raw_key
    try:
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, LEGACY_AAD)
        except InvalidTag as exc:
            raise VaultAuthenticationError(
                "vault authentication failed: invalid passphrase or corrupted envelope"
            ) from exc
    finally:
        _wipe(key)
    return bytearray(plaintext)


def migrate_legacy_v1_file(
    source_path: str | Path,
    dest_path: str | Path,
    passphrase: str,
    *,
    new_passphrase: str | None = None,
) -> dict[str, Any]:
    """Explicitly migrate a legacy v0.1 scrypt envelope to a v2 vault envelope."""
    source_secret = _require_passphrase(passphrase)
    if new_passphrase is None:
        dest_secret = source_secret
    else:
        dest_secret = _require_passphrase(new_passphrase)
    salt, nonce, ciphertext, legacy_params = _read_legacy_source(source_path)
    payload = _unseal_legacy(source_secret, salt, nonce, ciphertext, legacy_params)
    payload_length = len(payload)
    try:
        envelope = seal_payload_v2(payload, dest_secret)
    finally:
        _wipe(payload)
    try:
        _write_envelope_atomic(Path(dest_path), envelope)
    except VaultError as exc:
        raise VaultMigrationError("failed to write migrated v2 vault") from exc
    source_text = str(source_path)
    dest_text = str(dest_path)
    return {
        "migrated": True,
        "source": source_text,
        "dest": dest_text,
        "source_path": source_text,
        "dest_path": dest_text,
        "legacy_version": LEGACY_VERSION,
        "legacy_scheme": LEGACY_SEAL,
        "legacy_params": dict(legacy_params),
        "payload_length": payload_length,
        "payload_bytes": payload_length,
        "passphrase_rotated": new_passphrase is not None,
    }
