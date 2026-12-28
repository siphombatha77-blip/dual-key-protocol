"""Out-of-band unlock keyring bridge for Onyx v1.0.

The local terminal CLI unseals the Aegis Seal v2 master vault with the
passphrase, generates an ephemeral 32-byte unlock handle, and stores ONLY the
64-character lowercase hex handle in the OS keyring. The unlocked master key is
written to an encrypted sidecar cache (``<vault>.unlock``) whose AES-256-GCM key
is derived from the handle with HKDF-SHA256. Passphrases, ``k_master`` bytes,
and the handle never appear in status dictionaries, error messages, or logs.

When the handle is missing, the cache is absent/corrupt, or the TTL has
elapsed, all read paths fail closed by returning ``None`` (or a structured
``LOCKED_OUT_OF_BAND`` status) so the MCP server never asks for a passphrase in
chat.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import keyring
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from onyx.crypto import vault

KEYRING_SERVICE = "onyx"
KEYRING_USERNAME = "unlock_handle"
HANDLE_HEX_LEN = 64
MAX_HANDLE_UTF16LE_BYTES = 512
DEFAULT_TTL_SECONDS = 1800
MAX_TTL_SECONDS = 86400
UNLOCK_CACHE_VERSION = 1
LOCKED_OUT_OF_BAND = "LOCKED_OUT_OF_BAND"

UNLOCKED = "UNLOCKED"
UNLOCK_KEK_INFO = b"onyx:unlock-handle:v1"
UNLOCK_CACHE_AAD = b"onyx:unlock-cache:v1"
NONCE_BYTES = 12
KEK_BYTES = 32
GCM_TAG_BYTES = 16
K_MASTER_BYTES = 32
LOCKED_MESSAGE = (
    "Run 'onyx unlock --ttl 30m' locally to unlock the vault out-of-band; "
    "never send unlock secrets in chat."
)

_HANDLE_RE = re.compile(r"^[0-9a-f]{64}$")
_SID_RE = re.compile(r"^[\x21-\x7e]{1,128}$")
_TTL_RE = re.compile(r"^([0-9]+)([smh])$", re.IGNORECASE)
_TTL_MULTIPLIERS = {"s": 1, "m": 60, "h": 3600}

_ENVELOPE_KEYS = frozenset({"version", "nonce", "ciphertext"})
_PAYLOAD_KEYS = frozenset({"v", "vault", "sid", "k_master", "expires_utc"})


class KeyringBridgeError(Exception):
    """Base error for out-of-band unlock bridge failures (secret-free)."""


class UnlockRequiredError(KeyringBridgeError):
    """Raised when an operation requires an active out-of-band unlock."""

    def __init__(self, message: str = LOCKED_MESSAGE) -> None:
        super().__init__(message)


class _CacheError(Exception):
    """Internal fail-closed cache parse/validation error."""


class _DuplicateKeyError(ValueError):
    pass


@dataclass(frozen=True)
class UnlockedMaster:
    k_master: bytes = field(repr=False)
    sid: str
    vault_path: str
    expires_utc: int


def _wipe(buf: bytearray) -> None:
    for index in range(len(buf)):
        buf[index] = 0


def _is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _resolve_now(now_utc: int | None) -> int:
    if now_utc is None:
        return int(time.time())
    if not _is_exact_int(now_utc):
        raise KeyringBridgeError("now_utc must be an integer epoch timestamp")
    return now_utc


def _validate_ttl(ttl_seconds: Any) -> int:
    if (
        not _is_exact_int(ttl_seconds)
        or ttl_seconds <= 0
        or ttl_seconds > MAX_TTL_SECONDS
    ):
        raise KeyringBridgeError(
            f"ttl_seconds must be an integer between 1 and {MAX_TTL_SECONDS}"
        )
    return ttl_seconds


def parse_ttl_seconds(text: str) -> int:
    """Parse a TTL string like ``30m``, ``2h``, or ``45s`` into seconds.

    Units are case-insensitive and must be explicit (``s``, ``m``, or ``h``).
    Plain digit strings such as ``"1800"`` are rejected as ambiguous. The TTL
    must be a positive integer no greater than ``MAX_TTL_SECONDS`` (86400).
    Surrounding whitespace is ignored; whitespace between the number and unit,
    signs, decimal points, and zero values are rejected.
    """
    if not isinstance(text, str):
        raise KeyringBridgeError("TTL must be a string such as '30m', '2h', or '45s'")
    match = _TTL_RE.fullmatch(text.strip())
    if match is None:
        raise KeyringBridgeError("TTL must be a positive integer with unit 's', 'm', or 'h'")
    digits, unit = match.groups()
    if len(digits) > 9:
        raise KeyringBridgeError(
            f"TTL must not exceed {MAX_TTL_SECONDS} seconds"
        )
    try:
        value = int(digits, 10)
    except ValueError:
        raise KeyringBridgeError("TTL must be a positive integer") from None
    if value <= 0:
        raise KeyringBridgeError("TTL must be a positive integer")
    seconds = value * _TTL_MULTIPLIERS[unit.lower()]
    if seconds <= 0 or seconds > MAX_TTL_SECONDS:
        raise KeyringBridgeError(
            f"TTL must not exceed {MAX_TTL_SECONDS} seconds"
        )
    return seconds


def handle_size_valid(handle: str) -> bool:
    """Return True only for a 64-char lowercase hex handle within size caps."""
    if not isinstance(handle, str):
        return False
    if _HANDLE_RE.fullmatch(handle) is None:
        return False
    try:
        encoded = handle.encode("utf-16-le")
    except UnicodeEncodeError:
        return False
    return len(encoded) <= MAX_HANDLE_UTF16LE_BYTES


def unlock_cache_path(vault_path: str | Path) -> Path:
    """Return the sidecar unlock cache path for a vault path."""
    return Path(str(Path(vault_path)) + ".unlock")


def _resolved_vault_path(vault_path: str | Path) -> str:
    return str(Path(vault_path).resolve(strict=False))


def _b64encode(data: bytes | bytearray) -> str:
    return base64.b64encode(bytes(data)).decode("ascii")


def _b64decode(value: Any, label: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise _CacheError(f"field {label} must be non-empty base64")
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise _CacheError(f"field {label} is not valid base64") from exc


def _loads_strict(text: str) -> Any:
    def _hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise _DuplicateKeyError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(text, object_pairs_hook=_hook)


def _derive_unlock_kek(handle: str) -> bytearray:
    if not handle_size_valid(handle):
        raise _CacheError("unlock handle failed validation")
    handle_bytes = bytes.fromhex(handle)
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=KEK_BYTES,
        salt=None,
        info=UNLOCK_KEK_INFO,
    )
    return bytearray(hkdf.derive(handle_bytes))


def _build_cache_plaintext(
    vault_str: str, sid: str, k_master: bytes | bytearray, expires_utc: int
) -> bytearray:
    payload = {
        "v": UNLOCK_CACHE_VERSION,
        "vault": vault_str,
        "sid": sid,
        "k_master": _b64encode(k_master),
        "expires_utc": expires_utc,
    }
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return bytearray(raw)


def _encrypt_cache_payload(plaintext: bytes | bytearray, handle: str) -> dict[str, Any]:
    nonce = os.urandom(NONCE_BYTES)
    key = _derive_unlock_kek(handle)
    try:
        ciphertext = AESGCM(key).encrypt(nonce, bytes(plaintext), UNLOCK_CACHE_AAD)
    except (ValueError, TypeError) as exc:
        raise KeyringBridgeError("failed to encrypt unlock cache") from None
    finally:
        _wipe(key)
    return {
        "version": UNLOCK_CACHE_VERSION,
        "nonce": _b64encode(nonce),
        "ciphertext": _b64encode(ciphertext),
    }


def _write_cache_atomic(destination: Path, envelope: dict[str, Any]) -> None:
    text = json.dumps(envelope, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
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
    except OSError:
        raise KeyringBridgeError("cannot write unlock cache file") from None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def store_unlock_handle(handle: str) -> None:
    """Store a validated handle in the OS keyring (exposed for tests/CLI)."""
    if not handle_size_valid(handle):
        raise KeyringBridgeError("unlock handle failed validation")
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, handle)
    except Exception:
        raise KeyringBridgeError(
            "failed to store unlock handle in OS keyring"
        ) from None


def load_unlock_handle() -> str | None:
    """Read and validate the keyring handle; return None if missing/invalid."""
    try:
        handle = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception:
        return None
    if not isinstance(handle, str) or not handle_size_valid(handle):
        return None
    return handle


def _parse_cache_envelope(text: str) -> tuple[bytes, bytes]:
    try:
        envelope = _loads_strict(text)
    except (json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise _CacheError("unlock cache is not valid JSON") from exc
    if not isinstance(envelope, dict):
        raise _CacheError("unlock cache must be a JSON object")
    if set(envelope.keys()) != set(_ENVELOPE_KEYS):
        raise _CacheError("unlock cache has invalid fields")
    version = envelope.get("version")
    if not _is_exact_int(version) or version != UNLOCK_CACHE_VERSION:
        raise _CacheError("unlock cache version is not supported")
    nonce = _b64decode(envelope.get("nonce"), "nonce")
    if len(nonce) != NONCE_BYTES:
        raise _CacheError("unlock cache nonce has an invalid length")
    ciphertext = _b64decode(envelope.get("ciphertext"), "ciphertext")
    if len(ciphertext) < GCM_TAG_BYTES:
        raise _CacheError("unlock cache ciphertext is too short")
    return nonce, ciphertext


def _parse_cache_payload(payload: bytes | bytearray, expected_vault: str) -> tuple[str, bytes, int]:
    try:
        text = bytes(payload).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _CacheError("unlock cache payload is not valid UTF-8") from exc
    try:
        data = _loads_strict(text)
    except (json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise _CacheError("unlock cache payload is not valid JSON") from exc
    if not isinstance(data, dict):
        raise _CacheError("unlock cache payload must be a JSON object")
    if set(data.keys()) != set(_PAYLOAD_KEYS):
        raise _CacheError("unlock cache payload has invalid fields")
    if not _is_exact_int(data.get("v")) or data.get("v") != UNLOCK_CACHE_VERSION:
        raise _CacheError("unlock cache payload version is not supported")
    vault_value = data.get("vault")
    if not isinstance(vault_value, str) or vault_value != expected_vault:
        raise _CacheError("unlock cache vault path does not match")
    sid = data.get("sid")
    if not isinstance(sid, str) or _SID_RE.fullmatch(sid) is None:
        raise _CacheError("unlock cache sid is invalid")
    k_master = _b64decode(data.get("k_master"), "k_master")
    if len(k_master) != K_MASTER_BYTES:
        raise _CacheError("unlock cache k_master has an invalid length")
    expires_utc = data.get("expires_utc")
    if not _is_exact_int(expires_utc):
        raise _CacheError("unlock cache expires_utc must be an integer")
    return sid, k_master, expires_utc


def _load_cache_master(
    vault_path: str | Path, handle: str, now: int
) -> UnlockedMaster | None:
    cache_path = unlock_cache_path(vault_path)
    try:
        text = cache_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        nonce, ciphertext = _parse_cache_envelope(text)
        key = _derive_unlock_kek(handle)
        try:
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, UNLOCK_CACHE_AAD)
        except (InvalidTag, ValueError):
            return None
        finally:
            _wipe(key)
        buf = bytearray(plaintext)
        try:
            expected_vault = _resolved_vault_path(vault_path)
            sid, k_master, expires_utc = _parse_cache_payload(buf, expected_vault)
        finally:
            _wipe(buf)
        if now >= expires_utc:
            return None
        return UnlockedMaster(
            k_master=k_master,
            sid=sid,
            vault_path=expected_vault,
            expires_utc=expires_utc,
        )
    except Exception:
        return None


def create_unlock_session(
    vault_path: str | Path,
    passphrase: str,
    *,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    now_utc: int | None = None,
) -> dict[str, Any]:
    """Unlock the vault locally and create an encrypted sidecar cache handle."""
    ttl = _validate_ttl(ttl_seconds)
    now = _resolve_now(now_utc)
    expires_utc = now + ttl
    vault_str = _resolved_vault_path(vault_path)
    contents = vault.open_vault(vault_path, passphrase)
    handle = secrets.token_hex(HANDLE_HEX_LEN // 2)
    if not handle_size_valid(handle):
        raise KeyringBridgeError("failed to generate a valid unlock handle")

    cache_path = unlock_cache_path(vault_path)
    plaintext = _build_cache_plaintext(
        vault_str, contents.sid, contents.k_master, expires_utc
    )
    try:
        envelope = _encrypt_cache_payload(plaintext, handle)
    finally:
        _wipe(plaintext)

    _write_cache_atomic(cache_path, envelope)
    try:
        store_unlock_handle(handle)
    except KeyringBridgeError:
        try:
            cache_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "state": UNLOCKED,
        "vault": vault_str,
        "sid": contents.sid,
        "expires_utc": expires_utc,
        "ttl_seconds": ttl,
        "cache_path": str(cache_path),
        "handle_chars": HANDLE_HEX_LEN,
    }


def load_unlocked_master(
    vault_path: str | Path, *, now_utc: int | None = None
) -> UnlockedMaster | None:
    """Return the decrypted master key if an unexpired handle+cache exists."""
    now = _resolve_now(now_utc)
    handle = load_unlock_handle()
    if handle is None:
        return None
    return _load_cache_master(vault_path, handle, now)


def get_lock_status(
    vault_path: str | Path, *, now_utc: int | None = None
) -> dict[str, Any]:
    """Return a non-secret lock status dictionary for a vault."""
    now = _resolve_now(now_utc)
    vault_str = _resolved_vault_path(vault_path)
    unlocked = load_unlocked_master(vault_path, now_utc=now)
    if unlocked is None:
        return {
            "state": LOCKED_OUT_OF_BAND,
            "vault": vault_str,
            "sid": None,
            "expires_utc": None,
            "remaining_seconds": None,
            "message": LOCKED_MESSAGE,
        }
    return {
        "state": UNLOCKED,
        "vault": unlocked.vault_path,
        "sid": unlocked.sid,
        "expires_utc": unlocked.expires_utc,
        "remaining_seconds": max(0, unlocked.expires_utc - now),
        "message": "Out-of-band unlock session is active.",
    }


def clear_unlock_session(vault_path: str | Path | None = None) -> dict[str, Any]:
    """Delete the keyring handle and optional vault cache file idempotently."""
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception:
        pass

    vault_value: str | None = None
    cache_removed = False
    if vault_path is not None:
        vault_value = _resolved_vault_path(vault_path)
        cache_path = unlock_cache_path(vault_path)
        try:
            if cache_path.exists():
                cache_path.unlink()
                cache_removed = True
        except OSError:
            raise KeyringBridgeError("cannot remove unlock cache file") from None

    return {
        "state": LOCKED_OUT_OF_BAND,
        "vault": vault_value,
        "cache_removed": cache_removed,
    }
