"""Password-sealed storage for the Aegis Seal (Attachment B).

The seal uses scrypt for password-based key derivation and AES-256-GCM for
authenticated encryption. The passphrase is never written to disk, logged, or
included in an error message.
"""

from __future__ import annotations

import base64
import binascii
import getpass
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_PASSWORD_ENV = "DUAL_KEY_PASSWORD"
SEAL_VERSION = 1
SEAL_TYPE = "dual-key-sealed-capability"
SEAL_SCHEME = "scrypt-aes256gcm-v1"

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024
SALT_BYTES = 16
NONCE_BYTES = 12
GCM_TAG_BYTES = 16
AAD = b"dual-key:aegis-seal:v1"


class SealError(Exception):
    pass


class PasswordRequiredError(SealError):
    pass


class SealAuthenticationError(SealError):
    pass


class SealFormatError(SealError):
    pass


def _require_password(password: Any) -> str:
    if not isinstance(password, str) or not password:
        raise PasswordRequiredError("a non-empty passphrase is required")
    return password


def _b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64decode(value: Any, label: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise SealFormatError(f"sealed field {label} must be non-empty base64")
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise SealFormatError(f"sealed field {label} is not valid base64") from exc


def _derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )


def seal_bytes(plaintext: bytes, password: str) -> dict[str, Any]:
    passphrase = _require_password(password)
    if not isinstance(plaintext, (bytes, bytearray)):
        raise TypeError("plaintext must be bytes")
    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    key = _derive_key(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, bytes(plaintext), AAD)
    return {
        "version": SEAL_VERSION,
        "type": SEAL_TYPE,
        "seal": SEAL_SCHEME,
        "kdf": {
            "name": "scrypt",
            "salt": _b64encode(salt),
            "n": SCRYPT_N,
            "r": SCRYPT_R,
            "p": SCRYPT_P,
            "dklen": SCRYPT_DKLEN,
        },
        "cipher": {
            "name": "AES-256-GCM",
            "nonce": _b64encode(nonce),
            "ciphertext": _b64encode(ciphertext),
        },
    }


def _validate_envelope(envelope: Any) -> tuple[bytes, bytes, bytes]:
    if not isinstance(envelope, dict):
        raise SealFormatError("sealed envelope must be a JSON object")
    if envelope.get("version") != SEAL_VERSION:
        raise SealFormatError(f"unsupported sealed envelope version")
    if envelope.get("type") != SEAL_TYPE:
        raise SealFormatError("sealed envelope type is not recognized")
    if envelope.get("seal") != SEAL_SCHEME:
        raise SealFormatError("sealed envelope scheme is not recognized")
    kdf = envelope.get("kdf")
    if not isinstance(kdf, dict):
        raise SealFormatError("sealed envelope kdf must be an object")
    if kdf.get("name") != "scrypt":
        raise SealFormatError("sealed envelope kdf must be scrypt")
    for key, expected in (
        ("n", SCRYPT_N),
        ("r", SCRYPT_R),
        ("p", SCRYPT_P),
        ("dklen", SCRYPT_DKLEN),
    ):
        value = kdf.get(key)
        if isinstance(value, bool) or value != expected:
            raise SealFormatError(f"unsupported scrypt parameter {key}")
    salt = _b64decode(kdf.get("salt"), "kdf.salt")
    if len(salt) != SALT_BYTES:
        raise SealFormatError("sealed salt has an invalid length")

    cipher = envelope.get("cipher")
    if not isinstance(cipher, dict):
        raise SealFormatError("sealed envelope cipher must be an object")
    if cipher.get("name") != "AES-256-GCM":
        raise SealFormatError("sealed envelope cipher must be AES-256-GCM")
    nonce = _b64decode(cipher.get("nonce"), "cipher.nonce")
    if len(nonce) != NONCE_BYTES:
        raise SealFormatError("sealed nonce has an invalid length")
    ciphertext = _b64decode(cipher.get("ciphertext"), "cipher.ciphertext")
    if len(ciphertext) < GCM_TAG_BYTES:
        raise SealFormatError("sealed ciphertext is too short")
    return salt, nonce, ciphertext


def unseal_bytes(envelope: Any, password: str) -> bytes:
    passphrase = _require_password(password)
    salt, nonce, ciphertext = _validate_envelope(envelope)
    key = _derive_key(passphrase, salt)
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, AAD)
    except InvalidTag as exc:
        raise SealAuthenticationError(
            "invalid passphrase or corrupted seal"
        ) from exc


def seal_token(token: dict[str, Any], password: str) -> dict[str, Any]:
    if not isinstance(token, dict):
        raise TypeError("token must be a JSON object")
    plaintext = json.dumps(
        token,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return seal_bytes(plaintext, password)


def unseal_token(envelope: Any, password: str) -> dict[str, Any]:
    plaintext = unseal_bytes(envelope, password)
    try:
        token = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SealFormatError("sealed payload is not valid JSON") from exc
    if not isinstance(token, dict):
        raise SealFormatError("sealed payload must be a JSON object")
    return token


def is_sealed_envelope(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("type") == SEAL_TYPE
        and value.get("version") == SEAL_VERSION
    )


def seal_file(
    source_path: str | Path,
    sealed_path: str | Path,
    password: str,
) -> None:
    source = Path(source_path)
    destination = Path(sealed_path)
    try:
        plaintext = source.read_bytes()
    except OSError as exc:
        raise SealError(f"cannot read source: {exc}") from exc
    envelope = seal_bytes(plaintext, password)
    _write_envelope_atomic(destination, envelope)


def unseal_file(path: str | Path, password: str) -> bytes:
    envelope = _read_envelope(path)
    return unseal_bytes(envelope, password)


def _read_envelope(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SealFormatError(f"cannot read sealed file: {exc}") from exc
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SealFormatError("sealed file is not valid JSON") from exc
    if not isinstance(envelope, dict):
        raise SealFormatError("sealed file must contain a JSON object")
    return envelope


def _write_envelope_atomic(
    destination: Path, envelope: dict[str, Any]
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(envelope, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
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
        os.replace(tmp_path, destination)
        tmp_path = None
    except OSError as exc:
        raise SealError(f"cannot write sealed file: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def write_sealed_token(
    destination: str | Path,
    token: dict[str, Any],
    password: str,
) -> None:
    envelope = seal_token(token, password)
    _write_envelope_atomic(Path(destination), envelope)


def read_sealed_token(path: str | Path, password: str) -> dict[str, Any]:
    envelope = _read_envelope(path)
    if not is_sealed_envelope(envelope):
        raise SealFormatError("file is not a valid sealed capability")
    return unseal_token(envelope, password)


def _text_from_password_file(path: str | Path) -> str:
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PasswordRequiredError(
            f"cannot read password file: {exc}"
        ) from exc
    if raw.endswith("\n"):
        raw = raw[:-1]
    if raw.endswith("\r"):
        raw = raw[:-1]
    if "\n" in raw or "\r" in raw:
        raise PasswordRequiredError("password file must contain one line")
    if not raw:
        raise PasswordRequiredError("password file is empty")
    return raw


def resolve_password(
    explicit: str | None = None,
    *,
    password_file: str | Path | None = None,
    env_var: str = DEFAULT_PASSWORD_ENV,
    allow_prompt: bool = True,
) -> str:
    if explicit is not None:
        return _require_password(explicit)
    if password_file is not None:
        return _require_password(_text_from_password_file(password_file))
    env_value = os.environ.get(env_var)
    if env_value:
        return env_value
    if allow_prompt and getattr(sys.stdin, "isatty", lambda: False)():
        prompted = getpass.getpass("Aegis Seal passphrase: ")
        return _require_password(prompted)
    raise PasswordRequiredError(
        f"sealed Attachment B requires a passphrase via {env_var}, "
        "--password-file, or an interactive prompt"
    )
