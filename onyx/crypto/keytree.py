"""One-way HKDF-SHA256 compartment key tree and AES-256-GCM sealing."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from collections.abc import Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

COMPARTMENTS: tuple[str, ...] = (
    "meta_audit",
    "summary_public",
    "redacted_diff",
    "full_reasoning",
    "raw_pii_vault",
)
AAD_VERSION = 2
NONCE_BYTES = 12
TAG_BYTES = 16
KEY_BYTES = 32

_LOWER_HEX = frozenset("0123456789abcdef")
_ENVELOPE_KEYS = frozenset({"v", "comp", "turn", "nonce", "ct"})


class KeyTreeError(Exception):
    """Base exception for key tree derivation and compartment sealing."""


class UnknownCompartmentError(KeyTreeError, ValueError):
    """Raised when a compartment name is not one of the five canonical names."""


class CompartmentAuthenticationError(KeyTreeError):
    """Raised when compartment authentication fails."""


class KeyTreeFormatError(KeyTreeError, ValueError):
    """Raised when an input or envelope is malformed."""


def _require_key(value: object, field: str) -> bytes:
    if not isinstance(value, (bytes, bytearray, memoryview)):
        raise KeyTreeFormatError(f"{field} must be bytes")
    key = bytes(value)
    if len(key) != KEY_BYTES:
        raise KeyTreeFormatError(f"{field} must be exactly {KEY_BYTES} bytes")
    return key


def _require_sid(sid: object) -> str:
    if not isinstance(sid, str) or sid == "":
        raise KeyTreeFormatError("sid must be a non-empty string")
    try:
        sid.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise KeyTreeFormatError("sid must be valid UTF-8 text") from exc
    return sid


def _require_turn(turn: object) -> int:
    if isinstance(turn, bool) or not isinstance(turn, int) or turn < 0:
        raise KeyTreeFormatError("turn must be a non-negative integer")
    return turn


def _require_compartment(compartment: object) -> str:
    if not isinstance(compartment, str):
        raise KeyTreeFormatError("compartment must be a string")
    if compartment not in COMPARTMENTS:
        raise UnknownCompartmentError(f"unknown compartment: {compartment!r}")
    return compartment


def _require_sym_sha256(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(ch not in _LOWER_HEX for ch in value)
    ):
        raise KeyTreeFormatError(
            "sym_sha256 must be 64 lowercase hexadecimal characters"
        )
    return value


def _require_plaintext(plaintext: object) -> bytes:
    if isinstance(plaintext, str):
        try:
            return plaintext.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise KeyTreeFormatError("plaintext must be valid UTF-8 text") from exc
    if isinstance(plaintext, bytes):
        return plaintext
    raise KeyTreeFormatError("plaintext must be str or bytes")


def _hkdf(ikm: bytes, info: bytes) -> bytes:
    return HKDF(
        algorithm=SHA256(),
        length=KEY_BYTES,
        salt=None,
        info=info,
    ).derive(ikm)


def derive_session_key(k_master: bytes, sid: str) -> bytes:
    master = _require_key(k_master, "k_master")
    session_id = _require_sid(sid)
    return _hkdf(master, b"session:" + session_id.encode("utf-8"))


def derive_epoch_key(k_session: bytes, turn: int) -> bytes:
    session_key = _require_key(k_session, "k_session")
    turn_index = _require_turn(turn)
    epoch = str(turn_index // 10).encode("ascii")
    return _hkdf(session_key, b"epoch:" + epoch)


def derive_compartment_key(k_epoch: bytes, compartment: str) -> bytes:
    epoch_key = _require_key(k_epoch, "k_epoch")
    comp = _require_compartment(compartment)
    return _hkdf(epoch_key, b"comp:" + comp.encode("utf-8"))


def derive_compartment_key_for(
    k_master: bytes,
    sid: str,
    turn: int,
    compartment: str,
) -> bytes:
    comp = _require_compartment(compartment)
    turn_index = _require_turn(turn)
    session_key = derive_session_key(k_master, sid)
    epoch_key = derive_epoch_key(session_key, turn_index)
    return derive_compartment_key(epoch_key, comp)


def symbolic_sha256(payload: str | bytes) -> str:
    if isinstance(payload, str):
        try:
            data = payload.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise KeyTreeFormatError("payload must be valid UTF-8 text") from exc
    elif isinstance(payload, bytes):
        data = payload
    else:
        raise KeyTreeFormatError("payload must be str or bytes")
    return hashlib.sha256(data).hexdigest()


def canonical_aad(
    *,
    v: int = AAD_VERSION,
    sid: str,
    turn: int,
    comp: str,
    sym_sha256: str,
) -> bytes:
    if isinstance(v, bool) or not isinstance(v, int) or v != AAD_VERSION:
        raise KeyTreeFormatError(f"v must be {AAD_VERSION}")
    session_id = _require_sid(sid)
    turn_index = _require_turn(turn)
    compartment = _require_compartment(comp)
    digest = _require_sym_sha256(sym_sha256)
    payload = {
        "v": v,
        "sid": session_id,
        "turn": turn_index,
        "comp": compartment,
        "sym_sha256": digest,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64decode_strict(value: object, field: str) -> bytes:
    if not isinstance(value, str):
        raise KeyTreeFormatError(f"{field} must be a base64 string")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise KeyTreeFormatError(f"{field} is not valid base64") from exc
    if _b64encode(raw) != value:
        raise KeyTreeFormatError(f"{field} is not canonical base64")
    return raw


def _seal_with_epoch(
    *,
    k_epoch: bytes,
    sid: str,
    turn: int,
    comp: str,
    plaintext: bytes,
    sym_sha256: str,
    nonce: bytes | None,
) -> dict:
    comp_key = derive_compartment_key(k_epoch, comp)
    if nonce is None:
        nonce_bytes = os.urandom(NONCE_BYTES)
    else:
        if not isinstance(nonce, (bytes, bytearray, memoryview)):
            raise KeyTreeFormatError("nonce must be bytes")
        nonce_bytes = bytes(nonce)
        if len(nonce_bytes) != NONCE_BYTES:
            raise KeyTreeFormatError(f"nonce must be exactly {NONCE_BYTES} bytes")
    aad = canonical_aad(
        v=AAD_VERSION,
        sid=sid,
        turn=turn,
        comp=comp,
        sym_sha256=sym_sha256,
    )
    ciphertext = AESGCM(comp_key).encrypt(nonce_bytes, plaintext, aad)
    return {
        "v": AAD_VERSION,
        "comp": comp,
        "turn": turn,
        "nonce": _b64encode(nonce_bytes),
        "ct": _b64encode(ciphertext),
    }


def _parse_envelope(
    envelope: object,
    *,
    expected_comp: str,
    expected_turn: int,
) -> tuple[bytes, bytes]:
    if not isinstance(envelope, dict):
        raise KeyTreeFormatError("envelope must be a dict")
    if set(envelope) != _ENVELOPE_KEYS:
        raise KeyTreeFormatError("envelope has missing or unexpected fields")

    version = envelope["v"]
    if isinstance(version, bool) or not isinstance(version, int) or version != AAD_VERSION:
        raise KeyTreeFormatError(f"envelope v must be {AAD_VERSION}")

    env_comp = _require_compartment(envelope["comp"])
    if env_comp != expected_comp:
        raise KeyTreeFormatError("envelope compartment mismatch")

    env_turn = envelope["turn"]
    if isinstance(env_turn, bool) or not isinstance(env_turn, int) or env_turn < 0:
        raise KeyTreeFormatError("envelope turn must be a non-negative integer")
    if env_turn != expected_turn:
        raise KeyTreeFormatError("envelope turn mismatch")

    nonce = _b64decode_strict(envelope["nonce"], "nonce")
    if len(nonce) != NONCE_BYTES:
        raise KeyTreeFormatError(f"nonce must be exactly {NONCE_BYTES} bytes")

    ciphertext = _b64decode_strict(envelope["ct"], "ct")
    if len(ciphertext) < TAG_BYTES:
        raise KeyTreeFormatError("ct is shorter than the authentication tag")

    return nonce, ciphertext


def _open_with_epoch(
    *,
    k_epoch: bytes,
    sid: str,
    turn: int,
    comp: str,
    envelope: dict,
    sym_sha256: str,
) -> bytes:
    nonce, ciphertext = _parse_envelope(
        envelope,
        expected_comp=comp,
        expected_turn=turn,
    )
    comp_key = derive_compartment_key(k_epoch, comp)
    aad = canonical_aad(
        v=AAD_VERSION,
        sid=sid,
        turn=turn,
        comp=comp,
        sym_sha256=sym_sha256,
    )
    try:
        return AESGCM(comp_key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise CompartmentAuthenticationError(
            "compartment authentication failed"
        ) from exc


def seal_compartment(
    *,
    k_master: bytes,
    sid: str,
    turn: int,
    comp: str,
    plaintext: str | bytes,
    sym_sha256: str,
    nonce: bytes | None = None,
) -> dict:
    master = _require_key(k_master, "k_master")
    session_id = _require_sid(sid)
    turn_index = _require_turn(turn)
    compartment = _require_compartment(comp)
    data = _require_plaintext(plaintext)
    digest = _require_sym_sha256(sym_sha256)
    session_key = derive_session_key(master, session_id)
    epoch_key = derive_epoch_key(session_key, turn_index)
    return _seal_with_epoch(
        k_epoch=epoch_key,
        sid=session_id,
        turn=turn_index,
        comp=compartment,
        plaintext=data,
        sym_sha256=digest,
        nonce=nonce,
    )


def open_compartment(
    *,
    k_master: bytes,
    sid: str,
    turn: int,
    comp: str,
    envelope: dict,
    sym_sha256: str,
) -> bytes:
    master = _require_key(k_master, "k_master")
    session_id = _require_sid(sid)
    turn_index = _require_turn(turn)
    compartment = _require_compartment(comp)
    digest = _require_sym_sha256(sym_sha256)
    session_key = derive_session_key(master, session_id)
    epoch_key = derive_epoch_key(session_key, turn_index)
    return _open_with_epoch(
        k_epoch=epoch_key,
        sid=session_id,
        turn=turn_index,
        comp=compartment,
        envelope=envelope,
        sym_sha256=digest,
    )


def seal_turn(
    *,
    k_master: bytes,
    sid: str,
    turn: int,
    symbolic_payload: str,
    compartments: dict[str, str | bytes],
) -> dict:
    master = _require_key(k_master, "k_master")
    session_id = _require_sid(sid)
    turn_index = _require_turn(turn)
    digest = symbolic_sha256(symbolic_payload)
    if not isinstance(compartments, dict) or not compartments:
        raise KeyTreeFormatError("compartments must be a non-empty dict")

    prepared: list[tuple[str, bytes]] = []
    for name, value in compartments.items():
        compartment = _require_compartment(name)
        prepared.append((compartment, _require_plaintext(value)))

    session_key = derive_session_key(master, session_id)
    epoch_key = derive_epoch_key(session_key, turn_index)
    sealed: dict[str, dict] = {}
    for compartment, data in prepared:
        sealed[compartment] = _seal_with_epoch(
            k_epoch=epoch_key,
            sid=session_id,
            turn=turn_index,
            comp=compartment,
            plaintext=data,
            sym_sha256=digest,
            nonce=None,
        )
    return {
        "v": AAD_VERSION,
        "turn": turn_index,
        "sym_sha256": digest,
        "compartments": sealed,
    }


def open_turn(
    *,
    k_master: bytes,
    sid: str,
    turn: int,
    sym_sha256: str,
    compartments: dict[str, dict],
    requested: Sequence[str],
) -> dict[str, bytes]:
    master = _require_key(k_master, "k_master")
    session_id = _require_sid(sid)
    turn_index = _require_turn(turn)
    digest = _require_sym_sha256(sym_sha256)
    if not isinstance(compartments, dict):
        raise KeyTreeFormatError("compartments must be a dict")
    if isinstance(requested, (str, bytes, bytearray)) or not isinstance(
        requested, Sequence
    ):
        raise KeyTreeFormatError("requested must be a sequence of compartment names")

    names: list[str] = []
    for name in requested:
        names.append(_require_compartment(name))

    session_key = derive_session_key(master, session_id)
    epoch_key = derive_epoch_key(session_key, turn_index)
    opened: dict[str, bytes] = {}
    for compartment in names:
        if compartment not in compartments:
            raise CompartmentAuthenticationError(
                "requested compartment is not available"
            )
        opened[compartment] = _open_with_epoch(
            k_epoch=epoch_key,
            sid=session_id,
            turn=turn_index,
            comp=compartment,
            envelope=compartments[compartment],
            sym_sha256=digest,
        )
    return opened