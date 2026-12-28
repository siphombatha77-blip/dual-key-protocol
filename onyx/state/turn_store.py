"""Local sealed-turn artifact store for Onyx v1.0 Phase 2.

Each sealed turn returned by :func:`onyx.crypto.keytree.seal_turn` is persisted
as one strict, canonical JSON file per turn under
``<directory>/<session_id>/turn_<index>.json``. Only AEAD envelopes and public
metadata are stored; plaintext compartments, raw keys, and passphrases never
enter the store.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from onyx.crypto.keytree import AAD_VERSION, COMPARTMENTS, NONCE_BYTES, TAG_BYTES

__all__ = [
    "TURN_STORE_VERSION",
    "TurnStore",
    "TurnStoreError",
    "TurnStoreExistsError",
    "TurnStoreFormatError",
    "TurnNotFoundError",
]

TURN_STORE_VERSION = 1

_SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_TURN_FILE_RE = re.compile(r"turn_([1-9][0-9]*)\.json")
_LOWER_HEX = frozenset("0123456789abcdef")
_RECORD_KEYS = frozenset(
    {"version", "session_id", "turn", "sym_sha256", "recorded_utc", "compartments"}
)
_ENVELOPE_KEYS = frozenset({"v", "comp", "turn", "nonce", "ct"})
_COMPARTMENT_NAMES = frozenset(COMPARTMENTS)


class TurnStoreError(Exception):
    """Base error for local sealed-turn artifact storage."""


class TurnNotFoundError(TurnStoreError):
    """No sealed-turn artifact exists for the requested session and turn."""


class TurnStoreFormatError(TurnStoreError):
    """The turn request or stored artifact is malformed or invalid."""


class TurnStoreExistsError(TurnStoreError):
    """A sealed-turn artifact already exists and overwrite was not enabled."""


def _require_exact_int(value: Any, field: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise TurnStoreFormatError(
            f"{field} must be an integer >= {minimum}"
        )
    return value


def _require_session_id(value: Any) -> str:
    if not isinstance(value, str) or _SESSION_ID_RE.fullmatch(value) is None:
        raise TurnStoreFormatError(
            "session_id must match [A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
        )
    if ".." in value or value.endswith("."):
        raise TurnStoreFormatError("session_id must not contain path traversal")
    return value


def _require_turn_index(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise TurnStoreFormatError("turn must be an integer >= 1")
    return value


def _require_sym_sha256(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(ch not in _LOWER_HEX for ch in value)
    ):
        raise TurnStoreFormatError(
            "sym_sha256 must be 64 lowercase hexadecimal characters"
        )
    return value


def _require_recorded_utc(value: Any) -> int:
    return _require_exact_int(value, "recorded_utc", minimum=0)


def _b64decode_strict(value: Any, field: str) -> bytes:
    if not isinstance(value, str):
        raise TurnStoreFormatError(f"{field} must be a base64 string")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise TurnStoreFormatError(f"{field} is not valid base64") from exc
    if base64.b64encode(raw).decode("ascii") != value:
        raise TurnStoreFormatError(f"{field} is not canonical base64")
    return raw


def _validate_envelope(
    envelope: Any, *, expected_comp: str, expected_turn: int
) -> dict[str, Any]:
    if not isinstance(envelope, dict):
        raise TurnStoreFormatError("envelope must be a dict")
    if set(envelope) != _ENVELOPE_KEYS:
        raise TurnStoreFormatError("envelope has missing or unexpected fields")

    version = envelope["v"]
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != AAD_VERSION
    ):
        raise TurnStoreFormatError(f"envelope v must be {AAD_VERSION}")

    comp = envelope["comp"]
    if not isinstance(comp, str) or comp not in _COMPARTMENT_NAMES:
        raise TurnStoreFormatError("envelope compartment is invalid")
    if comp != expected_comp:
        raise TurnStoreFormatError("envelope compartment mismatch")

    env_turn = envelope["turn"]
    if (
        isinstance(env_turn, bool)
        or not isinstance(env_turn, int)
        or env_turn < 1
    ):
        raise TurnStoreFormatError("envelope turn must be an integer >= 1")
    if env_turn != expected_turn:
        raise TurnStoreFormatError("envelope turn mismatch")

    nonce = _b64decode_strict(envelope["nonce"], "nonce")
    if len(nonce) != NONCE_BYTES:
        raise TurnStoreFormatError(f"nonce must be exactly {NONCE_BYTES} bytes")

    ciphertext = _b64decode_strict(envelope["ct"], "ct")
    if len(ciphertext) < TAG_BYTES:
        raise TurnStoreFormatError("ct is shorter than the authentication tag")

    return dict(envelope)


def _validate_compartments(value: Any, *, expected_turn: int) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise TurnStoreFormatError("compartments must be a non-empty dict")
    validated: dict[str, Any] = {}
    for name, envelope in value.items():
        if not isinstance(name, str) or name not in _COMPARTMENT_NAMES:
            raise TurnStoreFormatError(f"unknown compartment: {name!r}")
        validated[name] = _validate_envelope(
            envelope, expected_comp=name, expected_turn=expected_turn
        )
    return validated


def _reject_constant(token: str) -> Any:
    raise TurnStoreFormatError(f"invalid JSON constant: {token}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TurnStoreFormatError("duplicate JSON key")
        result[key] = value
    return result


def _canonical_json(record: dict[str, Any]) -> str:
    return (
        json.dumps(
            record,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )


def _atomic_write(destination: Path, text: str, *, overwrite: bool) -> None:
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
        if not overwrite and destination.exists():
            raise TurnStoreExistsError(
                f"turn artifact already exists: {destination.name}"
            )
        os.replace(tmp_path, destination)
        tmp_path = None
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
    except TurnStoreError:
        raise
    except OSError as exc:
        raise TurnStoreError(f"cannot write turn artifact: {exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


class TurnStore:
    """Filesystem store of sealed turn envelopes keyed by session and turn."""

    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)

    def _session_dir(self, session_id: str) -> Path:
        return self.directory / _require_session_id(session_id)

    def _turn_path(self, session_id: str, turn_index: int) -> Path:
        sid = _require_session_id(session_id)
        turn = _require_turn_index(turn_index)
        return self.directory / sid / f"turn_{turn}.json"

    def save_turn(
        self,
        session_id: str,
        turn_index: int,
        *,
        sym_sha256: str,
        compartments: dict[str, dict[str, Any]],
        recorded_utc: int | None = None,
        overwrite: bool = False,
    ) -> Path:
        sid = _require_session_id(session_id)
        turn = _require_turn_index(turn_index)
        digest = _require_sym_sha256(sym_sha256)
        if recorded_utc is None:
            recorded = int(time.time())
        else:
            recorded = _require_recorded_utc(recorded_utc)
        validated = _validate_compartments(compartments, expected_turn=turn)

        destination = self.directory / sid / f"turn_{turn}.json"
        if not overwrite and destination.exists():
            raise TurnStoreExistsError(
                f"turn artifact already exists: {sid}/turn_{turn}.json"
            )

        record = {
            "version": TURN_STORE_VERSION,
            "session_id": sid,
            "turn": turn,
            "sym_sha256": digest,
            "recorded_utc": recorded,
            "compartments": validated,
        }
        text = _canonical_json(record)
        _atomic_write(destination, text, overwrite=overwrite)
        return destination

    def load_turn(self, session_id: str, turn_index: int) -> dict[str, Any]:
        sid = _require_session_id(session_id)
        turn = _require_turn_index(turn_index)
        path = self._turn_path(sid, turn)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise TurnNotFoundError(
                f"turn artifact not found: {sid}/turn_{turn}.json"
            ) from None
        except UnicodeDecodeError as exc:
            raise TurnStoreFormatError(
                "turn artifact is not valid UTF-8"
            ) from exc
        except OSError as exc:
            raise TurnStoreError(f"cannot read turn artifact: {exc}") from exc

        try:
            record = json.loads(
                text,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
            )
        except TurnStoreFormatError:
            raise
        except (json.JSONDecodeError, RecursionError) as exc:
            raise TurnStoreFormatError("turn artifact is not valid JSON") from exc

        if not isinstance(record, dict):
            raise TurnStoreFormatError("turn artifact must be a JSON object")
        if set(record) != _RECORD_KEYS:
            raise TurnStoreFormatError(
                "turn artifact has missing or unexpected fields"
            )

        version = record["version"]
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version != TURN_STORE_VERSION
        ):
            raise TurnStoreFormatError(
                f"unsupported turn store version: {version!r}"
            )

        record_sid = _require_session_id(record["session_id"])
        if record_sid != sid:
            raise TurnStoreFormatError("turn artifact session_id mismatch")

        record_turn = _require_turn_index(record["turn"])
        if record_turn != turn:
            raise TurnStoreFormatError("turn artifact turn mismatch")

        digest = _require_sym_sha256(record["sym_sha256"])
        recorded = _require_recorded_utc(record["recorded_utc"])
        validated = _validate_compartments(
            record["compartments"], expected_turn=turn
        )

        return {
            "version": TURN_STORE_VERSION,
            "session_id": sid,
            "turn": turn,
            "sym_sha256": digest,
            "recorded_utc": recorded,
            "compartments": validated,
        }

    def turn_exists(self, session_id: str, turn_index: int) -> bool:
        path = self._turn_path(session_id, turn_index)
        return path.is_file()

    def list_turns(self, session_id: str) -> list[int]:
        sdir = self._session_dir(session_id)
        try:
            if not sdir.is_dir():
                return []
            entries = list(sdir.iterdir())
        except OSError as exc:
            raise TurnStoreError(f"cannot list turn artifacts: {exc}") from exc
        turns: list[int] = []
        for entry in entries:
            match = _TURN_FILE_RE.fullmatch(entry.name)
            if match is None or not entry.is_file():
                continue
            index = int(match.group(1))
            if index >= 1:
                turns.append(index)
        return sorted(set(turns))

    def latest_turn(self, session_id: str) -> int | None:
        turns = self.list_turns(session_id)
        return turns[-1] if turns else None
