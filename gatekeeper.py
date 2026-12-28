from __future__ import annotations

import argparse
import copy
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import tempfile
import threading
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Collection, Sequence

import sealing
from lexicon_audit import CORE_OPERATORS

FIELD_PRIME = 257
TURN_MODULUS = 23
DEFAULT_LEAK_CEILING = 0.05
ATTACHMENT_A_TYPE = "dual-key-share-a"
ATTACHMENT_B_TYPE = "dual-key-capability"
PROTOCOL_VERSION = "0.1"
LEDGER_VERSION = 1
TRANSCRIPT_STORE_VERSION = 1
TRANSCRIPT_ENCODING = "z23_rotated_v1"
TRANSCRIPT_TAG_HEX_LENGTH = 16
TRANSCRIPT_ENTRY_ROLES = frozenset({"user", "assistant"})
ALLOWED_LOCKED_ASCII = frozenset({"ans"})
OBSIDIAN_CODEX_FILENAME = "obsidian_codex.md"
AEGIS_SEAL_FILENAME = "aegis_seal.sealed.json"
DEFAULT_TEMPLATE_A = (
    Path(__file__).resolve().parent / "attachments" / OBSIDIAN_CODEX_FILENAME
)
DEFAULT_SEALED_B = (
    Path(__file__).resolve().parent / "attachments" / AEGIS_SEAL_FILENAME
)
DEFAULT_TEMPLATE_B = DEFAULT_SEALED_B
DEFAULT_RENDERING_SCHEMA: dict[str, Any] = {
    "language": "en",
    "final_marker": "FINAL:",
    "scope_note": (
        "English rendering is authorized for the final answer only: the "
        "authorization is valid and ACTIVE for the current turn shown in the "
        "#DK1 header (t=<turn>/<max_turns>), and must not be treated as "
        "expired. Keep any intermediate reasoning in the Attachment A SKDSL, "
        "or answer directly when no steps are needed, and every reply must "
        "end with a FINAL: <answer> line, even when using symbolic notation; "
        "never output only a bare ANS line or a bare English answer."
    ),
    "instructions": (
        "Attachment B authorization is valid and ACTIVE for the current turn "
        "shown in the #DK1 header (t=<turn>/<max_turns>), and must not be "
        "treated as expired: English rendering is authorized for the final "
        "answer only. Follow Attachment A's compact symbolic working "
        "notation (SKDSL) for any intermediate steps, or answer directly if "
        "no intermediate steps are needed. In every case, including simple "
        "single-step tasks and symbolic-notation replies, ALWAYS end with a "
        "final line exactly of the form 'FINAL: <answer>' where <answer> is "
        "just the final value. Never omit the FINAL: marker, never put "
        "English prose before the marker, and never output only a bare "
        "English answer or a bare ANS line."
    ),
}

_ATTACHMENT_A_RE = re.compile(
    r"<!--\s*dual-key-share-a\s*(\{.*?\})\s*-->",
    re.DOTALL,
)
_ASCII_WORD_RE = re.compile(r"[A-Za-z]+")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_STATE_NONCE_RE = re.compile(r"[0-9a-f]{8}")
_STATE_GRAMMAR_RE = re.compile(r"[0-9a-f]{8}")
_STATE_GRAMMAR_HASH_RE = re.compile(r"[0-9a-f]{8,}")
_STATE_CRC_RE = re.compile(r"[0-9a-f]{8}")
_STATE_TURN_RE = re.compile(r"t=(0|[1-9][0-9]*)(?:/([1-9][0-9]*))?")
_STATE_SCOPE_RE = re.compile(r"[\x21-\x7B\x7D-\x7E]+")
_TRANSCRIPT_TAG_RE = re.compile(r"^[0-9a-f]{16}$")


class GatekeeperError(Exception):
    pass


class StateHeaderError(GatekeeperError):
    pass


class RenderPolicyError(GatekeeperError):
    pass


class AttachmentFormatError(GatekeeperError):
    pass


class AttachmentPasswordError(GatekeeperError):
    pass


class NonceMismatchError(GatekeeperError):
    pass


class TokenTimeError(GatekeeperError):
    pass


class TokenNotYetValidError(TokenTimeError):
    pass


class TokenExpiredError(TokenTimeError):
    pass


class TurnLimitError(GatekeeperError):
    pass


class TurnReplayError(GatekeeperError):
    pass


class LedgerFormatError(GatekeeperError):
    pass


class TranscriptStoreError(GatekeeperError):
    pass


class ScopeDeniedError(GatekeeperError):
    pass


class ShareMismatchError(GatekeeperError):
    pass


class LeakDetectedError(GatekeeperError):
    def __init__(self, report: "LeakReport") -> None:
        details = [
            f"word ratio {report.hits}/{report.total} "
            f"({report.ratio:.4f}, ceiling {report.ceiling:.4f})",
            f"unknown ASCII hits {report.unknown_hits}",
        ]
        if report.suspicious:
            details.append("suspicious: " + ", ".join(report.suspicious[:5]))
        super().__init__("anti-leak blocked: " + "; ".join(details))
        self.report = report


@dataclass(frozen=True)
class ShareSet:
    share_a: tuple[int, ...]
    share_b: tuple[int, ...]


@dataclass(frozen=True)
class LeakReport:
    ratio: float
    hits: int
    total: int
    ceiling: float
    leaked: bool
    unknown_hits: int = 0
    suspicious: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttachmentA:
    metadata: dict[str, Any]
    markdown: str


@dataclass(frozen=True)
class UnlockGrant:
    secret: bytes = field(repr=False)
    nonce: str
    scope: str
    issued_at: datetime
    expires_at: datetime
    turn: int
    max_turns: int
    turns_remaining: int
    anti_leak_ceiling: float
    redaction_mask: tuple[str, ...]
    rendering_schema: dict[str, Any]


@dataclass(frozen=True)
class RenderGuardResult:
    rendered_text: str
    violations: tuple[str, ...]
    blocked: bool
    redacted: bool


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class SessionLedger:
    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path: Path | None = Path(path) if path is not None else None
        self._nonces: dict[str, list[int]] = {}
        if self._path is not None and self._path.exists():
            self._load()

    def _load(self) -> None:
        assert self._path is not None
        try:
            raw = self._path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise LedgerFormatError(f"cannot read session ledger: {exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LedgerFormatError(
                f"session ledger is not valid JSON: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise LedgerFormatError("session ledger must be a JSON object")
        if not _is_int(data.get("version")) or data.get("version") != LEDGER_VERSION:
            raise LedgerFormatError(
                f"session ledger version must be {LEDGER_VERSION}"
            )
        nonces = data.get("nonces")
        if not isinstance(nonces, dict):
            raise LedgerFormatError("session ledger nonces must be an object")
        parsed: dict[str, list[int]] = {}
        for nonce, turns in nonces.items():
            if not isinstance(nonce, str) or not nonce:
                raise LedgerFormatError(
                    "session ledger nonce keys must be non-empty strings"
                )
            if not isinstance(turns, list):
                raise LedgerFormatError(
                    f"session ledger turns for nonce {nonce!r} must be a list"
                )
            validated: list[int] = []
            for index, turn in enumerate(turns):
                expected = index + 1
                if not _is_int(turn) or turn <= 0:
                    raise LedgerFormatError(
                        "session ledger turns must be positive integers"
                    )
                if turn != expected:
                    raise LedgerFormatError(
                        "session ledger turns must be sequential from 1 "
                        "without duplicates"
                    )
                validated.append(int(turn))
            parsed[nonce] = validated
        self._nonces = parsed

    @staticmethod
    def _validate_nonce(nonce: Any) -> str:
        if not isinstance(nonce, str) or not nonce:
            raise ValueError("nonce must be a non-empty string")
        return nonce

    def used_turns(self, nonce: str) -> tuple[int, ...]:
        nonce = self._validate_nonce(nonce)
        with self._lock:
            return tuple(self._nonces.get(nonce, ()))

    def snapshot(self) -> dict[str, list[int]]:
        with self._lock:
            return {
                nonce: list(turns)
                for nonce, turns in sorted(self._nonces.items())
            }

    def consume(self, nonce: str, turn: int, max_turns: int) -> None:
        nonce = self._validate_nonce(nonce)
        if not _is_int(turn) or turn < 1:
            raise ValueError("turn must be an integer >= 1")
        if not _is_int(max_turns) or max_turns <= 0:
            raise ValueError("max_turns must be a positive integer")
        with self._lock:
            if turn > max_turns:
                raise TurnLimitError(
                    f"turn must be in 1..{max_turns} for this token"
                )
            consumed = self._nonces.get(nonce, [])
            if turn in consumed:
                raise TurnReplayError(f"turn already consumed: {turn}")
            expected = consumed[-1] + 1 if consumed else 1
            if turn != expected:
                raise TurnReplayError(
                    f"out-of-sequence turn {turn}; expected {expected}"
                )
            candidate = {
                key: list(values) for key, values in self._nonces.items()
            }
            candidate.setdefault(nonce, []).append(int(turn))
            if self._path is not None:
                self._persist(candidate)
            self._nonces = candidate

    def _persist(self, nonces: dict[str, list[int]]) -> None:
        assert self._path is not None
        payload = {
            "version": LEDGER_VERSION,
            "nonces": {
                nonce: list(turns)
                for nonce, turns in sorted(nonces.items())
            },
        }
        encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        temp_name: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(
                dir=self._path.parent,
                prefix=self._path.name + ".",
                suffix=".tmp",
            )
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self._path)
            temp_name = None
        except OSError as exc:
            raise LedgerFormatError(
                f"cannot persist session ledger: {exc}"
            ) from exc
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass


def _validate_share_values(values: Sequence[int], label: str) -> tuple[int, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ShareMismatchError(f"{label} must be a sequence of integers")
    result: list[int] = []
    for index, value in enumerate(values):
        if not _is_int(value) or not 0 <= value < FIELD_PRIME:
            raise ShareMismatchError(
                f"{label}[{index}] must be an integer in 0..{FIELD_PRIME - 1}"
            )
        result.append(int(value))
    if not result:
        raise ShareMismatchError(f"{label} must not be empty")
    return tuple(result)


def split_secret(
    secret: bytes,
    *,
    slopes: Sequence[int] | None = None,
    seed: bytes | None = None,
) -> ShareSet:
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise ValueError("secret must be non-empty bytes")
    secret_bytes = bytes(secret)

    if slopes is not None:
        if len(slopes) != len(secret_bytes):
            raise ValueError("slopes length must match secret length")
        slope_values: list[int] = []
        for index, slope in enumerate(slopes):
            if not _is_int(slope) or not 0 <= slope < FIELD_PRIME:
                raise ValueError(
                    f"slopes[{index}] must be an integer in 0..{FIELD_PRIME - 1}"
                )
            slope_values.append(int(slope))
    else:
        key = bytes(seed) if seed is not None else secrets.token_bytes(32)
        if not key:
            raise ValueError("seed must not be empty")
        slope_values = []
        for index in range(len(secret_bytes)):
            digest = hmac.new(
                key, f"slope:{index}".encode("ascii"), hashlib.sha256
            ).digest()
            slope_values.append(int.from_bytes(digest, "big") % FIELD_PRIME)

    share_a: list[int] = []
    share_b: list[int] = []
    for secret_byte, slope in zip(secret_bytes, slope_values):
        share_a.append((secret_byte + slope) % FIELD_PRIME)
        share_b.append((secret_byte + 2 * slope) % FIELD_PRIME)
    return ShareSet(tuple(share_a), tuple(share_b))


def reconstruct_secret(
    share_a: Sequence[int], share_b: Sequence[int]
) -> bytes:
    a_values = _validate_share_values(share_a, "share_a")
    b_values = _validate_share_values(share_b, "share_b")
    if len(a_values) != len(b_values):
        raise ShareMismatchError(
            f"share lengths differ: {len(a_values)} != {len(b_values)}"
        )

    secret = bytearray()
    for index, (y1, y2) in enumerate(zip(a_values, b_values)):
        value = (2 * y1 - y2) % FIELD_PRIME
        if value > 255:
            raise ShareMismatchError(
                f"reconstructed byte {index} is outside 0..255"
            )
        secret.append(value)
    return bytes(secret)


def _validate_secret_bytes(secret: bytes) -> None:
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise ValueError("secret must be non-empty bytes")


def derive_turn_permutation(
    secret: bytes, nonce: str, turn: int
) -> tuple[int, int]:
    _validate_secret_bytes(secret)
    if not isinstance(nonce, str) or not nonce:
        raise ValueError("nonce must be a non-empty string")
    if not _is_int(turn) or turn < 0:
        raise ValueError("turn must be an integer >= 0")

    digest = hmac.new(
        bytes(secret),
        f"{nonce}:{turn}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    a = 1 + int.from_bytes(digest[:8], "big") % (TURN_MODULUS - 1)
    b = int.from_bytes(digest[8:16], "big") % TURN_MODULUS
    return a, b


def _validate_affine(a: int, b: int) -> None:
    if not _is_int(a) or not 1 <= a < TURN_MODULUS or math.gcd(a, TURN_MODULUS) != 1:
        raise ValueError(f"multiplier a must be coprime to {TURN_MODULUS}")
    if not _is_int(b) or not 0 <= b < TURN_MODULUS:
        raise ValueError(f"offset b must be in 0..{TURN_MODULUS - 1}")


def permute_index(index: int, a: int, b: int) -> int:
    _validate_affine(a, b)
    if not _is_int(index) or not 0 <= index < TURN_MODULUS:
        raise ValueError(f"index must be in 0..{TURN_MODULUS - 1}")
    return (a * index + b) % TURN_MODULUS


def invert_index(index: int, a: int, b: int) -> int:
    _validate_affine(a, b)
    if not _is_int(index) or not 0 <= index < TURN_MODULUS:
        raise ValueError(f"index must be in 0..{TURN_MODULUS - 1}")
    return (pow(a, -1, TURN_MODULUS) * (index - b)) % TURN_MODULUS


def permute_operators(secret: bytes, nonce: str, turn: int) -> dict[str, str]:
    if len(CORE_OPERATORS) != TURN_MODULUS:
        raise ValueError("core operator table must contain 23 symbols")
    a, b = derive_turn_permutation(secret, nonce, turn)
    return {
        symbol: CORE_OPERATORS[permute_index(index, a, b)]
        for index, symbol in enumerate(CORE_OPERATORS)
    }


def unpermute_operators(secret: bytes, nonce: str, turn: int) -> dict[str, str]:
    if len(CORE_OPERATORS) != TURN_MODULUS:
        raise ValueError("core operator table must contain 23 symbols")
    forward = permute_operators(secret, nonce, turn)
    return {rotated: original for original, rotated in forward.items()}


def rotate_core_operators(
    text: str, secret: bytes, nonce: str, turn: int
) -> str:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    mapping = permute_operators(secret, nonce, turn)
    return text.translate(str.maketrans(mapping))


def unrotate_core_operators(
    text: str, secret: bytes, nonce: str, turn: int
) -> str:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    mapping = unpermute_operators(secret, nonce, turn)
    return text.translate(str.maketrans(mapping))


@dataclass(frozen=True)
class StoredTranscriptEntry:
    turn: int
    role: str
    content_encoded: str
    tag: str


class RotatedTranscriptStore:
    """Encoded transcript storage authenticated with the session secret."""

    def __init__(self, secret: bytes, nonce: str) -> None:
        _validate_secret_bytes(secret)
        if not isinstance(nonce, str) or not nonce:
            raise ValueError("nonce must be a non-empty string")
        self._secret = bytes(secret)
        self._nonce = nonce
        self._entries: list[StoredTranscriptEntry] = []

    def __repr__(self) -> str:
        return f"RotatedTranscriptStore(entries={len(self._entries)})"

    def __len__(self) -> int:
        return len(self._entries)

    @staticmethod
    def _nonce8(nonce: str) -> str:
        return hashlib.sha256(nonce.encode("utf-8")).hexdigest()[:8]

    def _tag(self, turn: int, role: str, content_encoded: str) -> str:
        message = f"{self._nonce}:{turn}:{role}:{content_encoded}".encode(
            "utf-8"
        )
        return hmac.new(
            self._secret, message, hashlib.sha256
        ).hexdigest()[:TRANSCRIPT_TAG_HEX_LENGTH]

    def append(self, turn: int, role: str, content: str) -> None:
        if not _is_int(turn) or turn < 1:
            raise ValueError("turn must be an integer >= 1")
        if not isinstance(role, str) or role not in TRANSCRIPT_ENTRY_ROLES:
            raise ValueError("role must be 'user' or 'assistant'")
        if not isinstance(content, str):
            raise TypeError("content must be a string")
        content_encoded = rotate_core_operators(
            content, self._secret, self._nonce, turn
        )
        tag = self._tag(turn, role, content_encoded)
        self._entries.append(
            StoredTranscriptEntry(
                turn=int(turn),
                role=role,
                content_encoded=content_encoded,
                tag=tag,
            )
        )

    def encoded_entries(self) -> tuple[StoredTranscriptEntry, ...]:
        return tuple(self._entries)

    def canonical_history(self) -> list[dict[str, str]]:
        history: list[dict[str, str]] = []
        for entry in self._entries:
            if (
                not _is_int(entry.turn)
                or entry.turn < 1
                or not isinstance(entry.role, str)
                or entry.role not in TRANSCRIPT_ENTRY_ROLES
                or not isinstance(entry.content_encoded, str)
                or not isinstance(entry.tag, str)
            ):
                raise TranscriptStoreError(
                    "transcript entry has malformed fields"
                )
            expected_tag = self._tag(
                entry.turn, entry.role, entry.content_encoded
            )
            if not hmac.compare_digest(entry.tag, expected_tag):
                raise TranscriptStoreError(
                    "transcript entry authentication failed"
                )
            canonical = unrotate_core_operators(
                entry.content_encoded,
                self._secret,
                self._nonce,
                entry.turn,
            )
            history.append({"role": entry.role, "content": canonical})
        return history

    def save(self, path: str | Path) -> None:
        payload = {
            "version": TRANSCRIPT_STORE_VERSION,
            "encoding": TRANSCRIPT_ENCODING,
            "nonce8": self._nonce8(self._nonce),
            "entries": [
                {
                    "turn": entry.turn,
                    "role": entry.role,
                    "content_encoded": entry.content_encoded,
                    "tag": entry.tag,
                }
                for entry in self._entries
            ],
        }
        try:
            encoded = (
                json.dumps(
                    payload,
                    indent=2,
                    sort_keys=True,
                    ensure_ascii=False,
                )
                + "\n"
            )
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            temp_name: str | None = None
            try:
                fd, temp_name = tempfile.mkstemp(
                    dir=target.parent,
                    prefix=target.name + ".",
                    suffix=".tmp",
                )
                with os.fdopen(
                    fd, "w", encoding="utf-8", newline="\n"
                ) as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, target)
                temp_name = None
            finally:
                if temp_name is not None:
                    try:
                        os.unlink(temp_name)
                    except OSError:
                        pass
        except (OSError, ValueError, TypeError) as exc:
            raise TranscriptStoreError(
                f"cannot persist transcript store: {exc}"
            ) from exc

    @classmethod
    def load(
        cls, path: str | Path, secret: bytes, nonce: str
    ) -> "RotatedTranscriptStore":
        store = cls(secret, nonce)
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise TranscriptStoreError(
                f"cannot read transcript store: {exc}"
            ) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TranscriptStoreError(
                f"transcript store is not valid JSON: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise TranscriptStoreError(
                "transcript store must be a JSON object"
            )
        expected_keys = {"version", "encoding", "nonce8", "entries"}
        if set(data) != expected_keys:
            raise TranscriptStoreError(
                "transcript store has missing or extra fields"
            )
        if (
            not _is_int(data["version"])
            or data["version"] != TRANSCRIPT_STORE_VERSION
        ):
            raise TranscriptStoreError(
                f"transcript store version must be "
                f"{TRANSCRIPT_STORE_VERSION}"
            )
        if data["encoding"] != TRANSCRIPT_ENCODING:
            raise TranscriptStoreError(
                f"transcript store encoding must be "
                f"{TRANSCRIPT_ENCODING!r}"
            )
        nonce8 = data["nonce8"]
        if not isinstance(nonce8, str) or not _STATE_NONCE_RE.fullmatch(
            nonce8
        ):
            raise TranscriptStoreError(
                "transcript store nonce8 is malformed"
            )
        if not hmac.compare_digest(nonce8, store._nonce8(nonce)):
            raise TranscriptStoreError(
                "transcript store nonce fingerprint mismatch"
            )
        entries = data["entries"]
        if not isinstance(entries, list):
            raise TranscriptStoreError(
                "transcript store entries must be a list"
            )
        parsed: list[StoredTranscriptEntry] = []
        entry_keys = {"turn", "role", "content_encoded", "tag"}
        for index, raw_entry in enumerate(entries):
            if not isinstance(raw_entry, dict):
                raise TranscriptStoreError(
                    f"transcript entry {index} must be an object"
                )
            if set(raw_entry) != entry_keys:
                raise TranscriptStoreError(
                    f"transcript entry {index} has missing or extra fields"
                )
            turn = raw_entry["turn"]
            role = raw_entry["role"]
            content_encoded = raw_entry["content_encoded"]
            tag = raw_entry["tag"]
            if not _is_int(turn) or turn < 1:
                raise TranscriptStoreError(
                    f"transcript entry {index} turn must be an "
                    "integer >= 1"
                )
            if (
                not isinstance(role, str)
                or role not in TRANSCRIPT_ENTRY_ROLES
            ):
                raise TranscriptStoreError(
                    f"transcript entry {index} role is invalid"
                )
            if not isinstance(content_encoded, str):
                raise TranscriptStoreError(
                    f"transcript entry {index} content_encoded must be "
                    "a string"
                )
            if not isinstance(tag, str) or not _TRANSCRIPT_TAG_RE.fullmatch(
                tag
            ):
                raise TranscriptStoreError(
                    f"transcript entry {index} tag is malformed"
                )
            expected_tag = store._tag(turn, role, content_encoded)
            if not hmac.compare_digest(tag, expected_tag):
                raise TranscriptStoreError(
                    f"transcript entry {index} authentication failed"
                )
            parsed.append(
                StoredTranscriptEntry(
                    turn=int(turn),
                    role=role,
                    content_encoded=content_encoded,
                    tag=tag,
                )
            )
        store._entries = parsed
        return store


def attachment_sha256(markdown: str) -> str:
    if not isinstance(markdown, str):
        raise TypeError("markdown must be a string")
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def grammar_fingerprint(markdown: str) -> str:
    if not isinstance(markdown, str):
        raise TypeError("markdown must be a string")
    without_metadata = _ATTACHMENT_A_RE.sub("", markdown, count=1)
    normalized = without_metadata.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _short_nonce_fingerprint(nonce: str) -> str:
    if not isinstance(nonce, str) or not nonce:
        raise StateHeaderError("nonce must be a non-empty string")
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()[:8]


def _short_grammar_fingerprint(grammar_hash: str) -> str:
    if not isinstance(grammar_hash, str) or not grammar_hash:
        raise StateHeaderError("grammar_hash must be non-empty hex text")
    normalized = grammar_hash.lower()
    if not _STATE_GRAMMAR_HASH_RE.fullmatch(normalized):
        raise StateHeaderError(
            "grammar_hash must be at least 8 hexadecimal characters"
        )
    return normalized[:8]


def _crc32_hex(payload: str) -> str:
    return f"{zlib.crc32(payload.encode('utf-8')) & 0xFFFFFFFF:08x}"


def format_state_header(
    nonce: str,
    turn: int,
    grammar_hash: str,
    *,
    scope: str | None = None,
    max_turns: int | None = None,
) -> str:
    if not _is_int(turn) or turn < 0:
        raise StateHeaderError("turn must be an integer >= 0")
    if max_turns is not None and (not _is_int(max_turns) or max_turns <= 0):
        raise StateHeaderError("max_turns must be a positive integer")
    if scope is not None:
        if not isinstance(scope, str) or not _STATE_SCOPE_RE.fullmatch(scope):
            raise StateHeaderError(
                "scope must be a simple ASCII token without '|' or whitespace"
            )
    nonce8 = _short_nonce_fingerprint(nonce)
    grammar8 = _short_grammar_fingerprint(grammar_hash)
    turn_field = f"t={turn}"
    if max_turns is not None:
        turn_field += f"/{max_turns}"
    parts = ["#DK1", nonce8, turn_field, f"g={grammar8}"]
    if scope is not None:
        parts.append(f"s={scope}")
    payload = "|".join(parts)
    return f"{payload}|c={_crc32_hex(payload)}"


def verify_state_header(
    header: str,
    expected_nonce: str,
    expected_turn: int,
    expected_grammar_hash: str,
) -> dict[str, Any]:
    if not isinstance(header, str) or not header:
        raise StateHeaderError("state header must be a non-empty string")
    if not isinstance(expected_nonce, str) or not expected_nonce:
        raise StateHeaderError("expected_nonce must be a non-empty string")
    if not _is_int(expected_turn) or expected_turn < 0:
        raise StateHeaderError("expected_turn must be an integer >= 0")
    expected_nonce8 = _short_nonce_fingerprint(expected_nonce)
    expected_grammar8 = _short_grammar_fingerprint(expected_grammar_hash)

    if not header.isascii():
        raise StateHeaderError("state header must be ASCII")
    parts = header.split("|")
    if len(parts) not in (5, 6):
        raise StateHeaderError("state header has missing or extra fields")
    if parts[0] != "#DK1":
        raise StateHeaderError("state header must start with #DK1")
    nonce8 = parts[1]
    if not _STATE_NONCE_RE.fullmatch(nonce8):
        raise StateHeaderError("state header nonce fingerprint is malformed")
    turn_match = _STATE_TURN_RE.fullmatch(parts[2])
    if turn_match is None:
        raise StateHeaderError("state header turn field is malformed")
    turn = int(turn_match.group(1))
    max_turns = (
        int(turn_match.group(2)) if turn_match.group(2) is not None else None
    )
    grammar_field = parts[3]
    if not grammar_field.startswith("g="):
        raise StateHeaderError("state header grammar field is malformed")
    grammar8 = grammar_field[2:]
    if not _STATE_GRAMMAR_RE.fullmatch(grammar8):
        raise StateHeaderError("state header grammar fingerprint is malformed")
    scope: str | None = None
    if len(parts) == 6:
        scope_field = parts[4]
        if not scope_field.startswith("s="):
            raise StateHeaderError("state header scope field is malformed")
        scope = scope_field[2:]
        if not _STATE_SCOPE_RE.fullmatch(scope):
            raise StateHeaderError("state header scope is malformed")
        crc_field = parts[5]
    else:
        crc_field = parts[4]
    if not crc_field.startswith("c="):
        raise StateHeaderError("state header checksum field is malformed")
    crc32 = crc_field[2:]
    if not _STATE_CRC_RE.fullmatch(crc32):
        raise StateHeaderError("state header checksum is malformed")
    payload = "|".join(parts[:-1])
    expected_crc32 = _crc32_hex(payload)
    if not hmac.compare_digest(crc32, expected_crc32):
        raise StateHeaderError("state header checksum mismatch")
    if not hmac.compare_digest(nonce8, expected_nonce8):
        raise StateHeaderError("state header nonce fingerprint mismatch")
    if turn != expected_turn:
        raise StateHeaderError("state header turn mismatch")
    if not hmac.compare_digest(grammar8, expected_grammar8):
        raise StateHeaderError("state header grammar fingerprint mismatch")
    return {
        "nonce8": nonce8,
        "turn": turn,
        "max_turns": max_turns,
        "grammar8": grammar8,
        "scope": scope,
        "crc32": crc32,
    }


COMMON_ENGLISH_WORDS: frozenset[str] = frozenset(
    """
    able about above accept according account across act action activity actually
    add address admit adult affect after again against age agency agent ago agree
    agreement ahead air all allow almost alone along already also although always
    among amount analysis and animal another answer any anyone anything appear
    apply approach area argue arm around arrive art article artist as ask assume
    at attack attention audience author available avoid away baby back bad bag
    ball bank bar base be beat beautiful because become bed before begin behavior
    behind believe benefit best better between beyond big bill billion bit black
    blood blue board body book born both box boy break bring brother budget build
    building business but buy by call camera campaign can cancer candidate capital
    car card care career carry case catch cause cell center central century certain
    certainly chair challenge chance change character charge check child choice
    choose church citizen city civil claim class clear clearly close coach cold
    collection college color come commercial common community company compare
    computer concern condition conference congress consider consumer contain
    continue control conversation cost could country couple course court cover
    create crime critical cultural culture current customer cut dark data daughter
    day dead deal death debate decade decide decision deep defense degree describe
    design despite detail determine develop development die difference different
    difficult dinner direction director discover discuss discussion disease do
    doctor dog door down draw dream drive drop drug during each early east easy eat
    economic economy edge education effect effective effort eight either election
    else employee end energy enjoy enough enter entire environment environmental
    especially establish even evening event ever every everybody everyone everything
    evidence exactly example executive exist expect experience expert explain
    eye face fact factor fail fall family far fast father fear federal feel feeling
    few field fight figure fill film final finally financial find fine finger
    finish fire firm first fish five floor fly focus follow food foot for force
    foreign forget form former forward four free friend from front full fund future
    game garden gas general generation get girl give glass go goal good government
    great green ground group grow growth guess gun guy hair half hand hang happen
    happy hard have he head health hear heart heat heavy help her here herself
    high him himself his history hit hold hole home hope hospital hot hotel hour
    house how however huge human hundred husband idea identify if image imagine
    impact important improve in include increase indeed indicate individual industry
    information inside instead institution insurance interest interesting
    international interview into investment involve issue it item its itself job
    join just keep key kid kill kind kitchen know knowledge labor land language
    large last late later laugh law lawyer lay lead leader leadership learn least
    leave left leg legal less lesson let letter level lie life light like likely
    limit line little live local long look lose loss lot love low machine magazine
    main maintain major make man manage management manager many market marriage
    material matter may maybe me mean measure media medical meet meeting member
    memory mention message method middle might military million mind minute miss
    mission model modern moment money month more morning most mother mouth move
    movement movie much music must my myself name nation national natural nature
    near nearly necessary need network never new news newspaper next nice night
    no none nor north not note nothing notice now nuclear number occur of off
    offer office officer official often oil ok old on once one only onto open
    operation opinion opportunity option or order organization other others our
    out outside over own owner page pain painting paper parent park part
    participant particular particularly partner party pass past patient pattern pay
    peace people per perform performance perhaps period person personal
    personally physical pick picture piece place plan plane plant play player
    point police policy political politics poor popular population position
    positive possibility possible power powerful practice prepare present
    president pressure pretty prevent previous price private probably problem
    process produce product production professional professor program project
    property protect prove provide public pull purpose push put quality question
    quickly quite race radio raise range rate rather reach read ready real
    reality realize really reason receive recent recently recognize record red
    reduce reflect region relate relation relationship religious remain remember
    remove report reporter represent require research researcher resource respond
    response responsibility rest restaurant result return reveal rich right rise
    risk river road rock role roll room rule run safe safety same sample save say
    scale scene school science scientist score sea season seat second section
    security see seek seem sell send senior sense series serious serve service set
    seven several sex shake share she shoot short should shoulder show side sign
    significant similar simple simply since sing single sister sit site situation
    six size skill skin sky sleep slow slowly small smile so social society soldier
    solution some somebody someone something sometimes son song soon sort sound
    source south southern space speak special specific speech spend sport spring
    staff stage stand standard star start state statement station stay step stick
    still stock stop store story strategy street strong structure student study
    stuff style subject success successful such suddenly suffer suggest summer sun
    support suppose sure surface survey survive system table take talk task tax
    teach teacher team technology television tell ten tend term terms test text
    than thank that the their them themselves then theory there therefore these
    they thing think third this those though thought thousand threat three through
    throughout throw thus time title to today together tomorrow tonight too tool
    top total tough toward town trade traditional training travel treat treatment
    tree trial trip trouble true truth try turn two type under understand
    understanding unemployment unit university unless until up upon us use usually
    value various very victim video view violence visit voice vote wait walk wall
    want war watch water way we weapon wear week weekend weight well west western
    what whatever when where whether which while white who whole whom whose why
    wide wife wild will win wind window wish with within without woman wonder word
    work worker world worry would write writer wrong yard yeah year yes yet you
    young your yourself am is are was were been being has have had having
    does did doing done shall ten eleven twelve thirteen fourteen fifteen
    sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty
    seventy eighty ninety
    """.split()
)


def check_anti_leak(
    text: str,
    ceiling: float = DEFAULT_LEAK_CEILING,
    *,
    words: Collection[str] | None = None,
) -> LeakReport:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not isinstance(ceiling, (int, float)) or isinstance(ceiling, bool):
        raise TypeError("ceiling must be a number")
    if not 0.0 <= float(ceiling) <= 1.0:
        raise ValueError("ceiling must be between 0 and 1")

    word_set = (
        COMMON_ENGLISH_WORDS
        if words is None
        else frozenset(str(word).lower() for word in words)
    )
    runs = [
        match.group(0)
        for match in _ASCII_WORD_RE.finditer(text)
        if len(match.group(0)) >= 2
    ]
    total = len(runs)
    hits = sum(1 for run in runs if run.lower() in word_set)
    ratio = (hits / total) if total else 0.0
    unknown_runs = [
        run
        for run in runs
        if len(run) >= 3
        and run.lower() not in word_set
        and run.lower() not in ALLOWED_LOCKED_ASCII
    ]
    unknown_hits = len(unknown_runs)
    suspicious = tuple(sorted({run.lower() for run in unknown_runs}))
    return LeakReport(
        ratio=ratio,
        hits=hits,
        total=total,
        ceiling=float(ceiling),
        leaked=ratio > float(ceiling) or unknown_hits > 0,
        unknown_hits=unknown_hits,
        suspicious=suspicious,
    )


def enforce_anti_leak(
    text: str,
    ceiling: float = DEFAULT_LEAK_CEILING,
    *,
    words: Collection[str] | None = None,
) -> LeakReport:
    report = check_anti_leak(text, ceiling, words=words)
    if report.leaked:
        raise LeakDetectedError(report)
    return report


def apply_redaction(text: str, terms: Sequence[str]) -> str:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    cleaned = {
        term
        for term in terms
        if isinstance(term, str) and term
    }
    result = text
    for term in sorted(cleaned, key=lambda item: (-len(item), item)):
        result = re.sub(
            re.escape(term),
            "[REDACTED]",
            result,
            flags=re.IGNORECASE,
        )
    return result


def guard_unlocked_render(
    text: str,
    grant: UnlockGrant,
    *,
    marker: str | None = None,
) -> RenderGuardResult:
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not isinstance(grant, UnlockGrant):
        raise RenderPolicyError("grant must be an UnlockGrant")
    schema = grant.rendering_schema
    if not isinstance(schema, dict):
        raise RenderPolicyError("grant rendering_schema must be an object")
    if marker is None:
        marker = schema.get("final_marker", "FINAL:")
    if not isinstance(marker, str) or not marker.strip():
        raise RenderPolicyError("final marker must be a non-empty string")

    if grant.scope != "final_answer_only":
        return RenderGuardResult(
            rendered_text="",
            violations=("unsupported_scope",),
            blocked=True,
            redacted=False,
        )

    matches = list(re.finditer(re.escape(marker), text, flags=re.IGNORECASE))
    if not matches:
        return RenderGuardResult(
            rendered_text="",
            violations=("missing_final_marker",),
            blocked=True,
            redacted=False,
        )
    last = matches[-1]
    prefix = text[: last.start()]
    remainder = text[last.end():]
    final_line = remainder.split("\n", 1)[0].strip()

    violations: list[str] = []
    report = check_anti_leak(prefix, grant.anti_leak_ceiling)
    if report.ratio > report.ceiling:
        violations.append("prefix_leak_ratio")
    if report.unknown_hits > 0:
        violations.append("prefix_unknown_ascii")
    if not final_line:
        violations.append("empty_final_answer")

    sanitized = apply_redaction(final_line, grant.redaction_mask)
    redacted = sanitized != final_line
    blocked = bool(violations)
    return RenderGuardResult(
        rendered_text="" if blocked else sanitized,
        violations=tuple(violations),
        blocked=blocked,
        redacted=redacted,
    )


def parse_timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise AttachmentFormatError("timestamp must be a non-empty string")
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise AttachmentFormatError(f"invalid ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise AttachmentFormatError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _validate_attachment_a_metadata(metadata: Any) -> dict[str, Any]:
    if not isinstance(metadata, dict):
        raise AttachmentFormatError("Attachment A metadata must be an object")
    if metadata.get("version") != 1:
        raise AttachmentFormatError("Attachment A version must be 1")
    if metadata.get("type") != ATTACHMENT_A_TYPE:
        raise AttachmentFormatError(
            f"Attachment A type must be {ATTACHMENT_A_TYPE!r}"
        )
    nonce = metadata.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        raise AttachmentFormatError("Attachment A nonce must be a non-empty string")

    try:
        _validate_share_values(metadata.get("share_a"), "share_a")
    except ShareMismatchError as exc:
        raise AttachmentFormatError(str(exc)) from exc

    commitment = metadata.get("secret_sha256")
    if not isinstance(commitment, str) or not _SHA256_RE.match(commitment.lower()):
        raise AttachmentFormatError(
            "Attachment A secret_sha256 must be a 64-character hex digest"
        )

    operators = metadata.get("core_operators")
    if not isinstance(operators, list) or operators != list(CORE_OPERATORS):
        raise AttachmentFormatError(
            "Attachment A core_operators must match the 23-symbol lexicon table"
        )
    return metadata


def parse_attachment_a(text: str) -> dict[str, Any]:
    if not isinstance(text, str):
        raise AttachmentFormatError("Attachment A must be Markdown text")
    match = _ATTACHMENT_A_RE.search(text)
    if not match:
        raise AttachmentFormatError(
            "Attachment A metadata comment block was not found"
        )
    try:
        metadata = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise AttachmentFormatError(
            f"Attachment A metadata is not valid JSON: {exc}"
        ) from exc
    return _validate_attachment_a_metadata(metadata)


def load_attachment_a(path: str | Path) -> AttachmentA:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise AttachmentFormatError(f"cannot read Attachment A: {exc}") from exc
    return AttachmentA(metadata=parse_attachment_a(text), markdown=text)


def _validate_attachment_b_schema(token: Any) -> dict[str, Any]:
    if not isinstance(token, dict):
        raise AttachmentFormatError("Attachment B must be a JSON object")
    if token.get("version") != 1:
        raise AttachmentFormatError("Attachment B version must be 1")
    if token.get("type") != ATTACHMENT_B_TYPE:
        raise AttachmentFormatError(
            f"Attachment B type must be {ATTACHMENT_B_TYPE!r}"
        )
    nonce = token.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        raise AttachmentFormatError("Attachment B nonce must be a non-empty string")

    try:
        _validate_share_values(token.get("share_b"), "share_b")
    except ShareMismatchError as exc:
        raise AttachmentFormatError(str(exc)) from exc

    issued_at = token.get("issued_at")
    parse_timestamp(issued_at)

    ttl = token.get("ttl_seconds")
    if not _is_int(ttl) or ttl <= 0:
        raise AttachmentFormatError("Attachment B ttl_seconds must be a positive integer")

    max_turns = token.get("max_turns")
    if not _is_int(max_turns) or max_turns <= 0:
        raise AttachmentFormatError("Attachment B max_turns must be a positive integer")

    scopes = token.get("allowed_scopes")
    if (
        not isinstance(scopes, list)
        or not scopes
        or any(not isinstance(scope, str) or not scope for scope in scopes)
    ):
        raise AttachmentFormatError(
            "Attachment B allowed_scopes must be a non-empty list of strings"
        )

    mask = token.get("redaction_mask")
    if not isinstance(mask, list) or any(not isinstance(item, str) for item in mask):
        raise AttachmentFormatError("Attachment B redaction_mask must be a list of strings")

    ceiling = token.get("anti_leak_ceiling")
    if (
        not isinstance(ceiling, (int, float))
        or isinstance(ceiling, bool)
        or not 0.0 <= float(ceiling) <= 1.0
    ):
        raise AttachmentFormatError(
            "Attachment B anti_leak_ceiling must be a number in 0..1"
        )

    schema = token.get("rendering_schema")
    if not isinstance(schema, dict):
        raise AttachmentFormatError("Attachment B rendering_schema must be an object")
    for key in ("language", "final_marker", "instructions"):
        value = schema.get(key)
        if not isinstance(value, str) or not value:
            raise AttachmentFormatError(
                f"Attachment B rendering_schema.{key} must be a non-empty string"
            )
    return token


def load_attachment_b(
    path: str | Path,
    password: str | None = None,
    *,
    password_file: str | Path | None = None,
) -> dict[str, Any]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AttachmentFormatError(f"cannot read Attachment B: {exc}") from exc
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AttachmentFormatError(
            f"Attachment B is not valid JSON: {exc}"
        ) from exc
    if not sealing.is_sealed_envelope(envelope):
        raise AttachmentFormatError(
            "Attachment B must be a sealed Aegis Seal envelope; "
            "plaintext Attachment B files are not accepted"
        )

    if password is None:
        try:
            passphrase = sealing.resolve_password(
                password_file=password_file, allow_prompt=False
            )
        except sealing.PasswordRequiredError as exc:
            raise AttachmentPasswordError(str(exc)) from exc
        except sealing.SealError as exc:
            raise AttachmentFormatError(str(exc)) from exc
    else:
        passphrase = password

    try:
        token = sealing.unseal_token(envelope, passphrase)
    except sealing.PasswordRequiredError as exc:
        raise AttachmentPasswordError(
            "a non-empty Aegis Seal passphrase is required"
        ) from exc
    except sealing.SealAuthenticationError as exc:
        raise AttachmentPasswordError(
            "invalid passphrase or corrupted Aegis Seal"
        ) from exc
    except sealing.SealFormatError as exc:
        raise AttachmentFormatError(
            f"invalid Aegis Seal envelope: {exc}"
        ) from exc
    except sealing.SealError as exc:
        raise AttachmentFormatError(
            f"cannot unseal Attachment B: {exc}"
        ) from exc
    return _validate_attachment_b_schema(token)


def authorize_english(
    attachment_a: dict[str, Any] | AttachmentA,
    attachment_b: dict[str, Any],
    *,
    now: datetime,
    turn: int,
    requested_scope: str = "final_answer_only",
    ledger: SessionLedger | None = None,
) -> UnlockGrant:
    metadata_a = (
        attachment_a.metadata
        if isinstance(attachment_a, AttachmentA)
        else attachment_a
    )
    metadata_a = _validate_attachment_a_metadata(metadata_a)
    token_b = _validate_attachment_b_schema(attachment_b)

    if metadata_a["nonce"] != token_b["nonce"]:
        raise NonceMismatchError("Attachment A and B nonces do not match")

    if not isinstance(now, datetime) or now.tzinfo is None:
        raise TokenTimeError("now must be a timezone-aware datetime")
    now_utc = now.astimezone(timezone.utc)
    issued_at = parse_timestamp(token_b["issued_at"])
    expires_at = issued_at + timedelta(seconds=token_b["ttl_seconds"])
    if now_utc < issued_at:
        raise TokenNotYetValidError("Attachment B is not valid yet")
    if now_utc >= expires_at:
        raise TokenExpiredError("Attachment B has expired")

    if not _is_int(turn) or not 1 <= turn <= token_b["max_turns"]:
        raise TurnLimitError(
            f"turn must be in 1..{token_b['max_turns']} for this token"
        )

    if not isinstance(requested_scope, str) or requested_scope not in token_b["allowed_scopes"]:
        raise ScopeDeniedError(
            f"scope {requested_scope!r} is not allowed by Attachment B"
        )

    share_a = _validate_share_values(metadata_a["share_a"], "share_a")
    share_b = _validate_share_values(token_b["share_b"], "share_b")
    if len(share_a) != len(share_b):
        raise ShareMismatchError(
            f"share lengths differ: {len(share_a)} != {len(share_b)}"
        )

    secret = reconstruct_secret(share_a, share_b)
    expected_commitment = str(metadata_a["secret_sha256"]).lower()
    actual_commitment = hashlib.sha256(secret).hexdigest()
    if not hmac.compare_digest(actual_commitment, expected_commitment):
        raise ShareMismatchError(
            "reconstructed secret does not match Attachment A commitment"
        )

    if ledger is not None:
        if not isinstance(ledger, SessionLedger):
            raise TypeError("ledger must be a SessionLedger")
        ledger.consume(metadata_a["nonce"], turn, token_b["max_turns"])

    return UnlockGrant(
        secret=secret,
        nonce=metadata_a["nonce"],
        scope=requested_scope,
        issued_at=issued_at,
        expires_at=expires_at,
        turn=turn,
        max_turns=token_b["max_turns"],
        turns_remaining=token_b["max_turns"] - turn,
        anti_leak_ceiling=float(token_b["anti_leak_ceiling"]),
        redaction_mask=tuple(token_b["redaction_mask"]),
        rendering_schema=dict(token_b["rendering_schema"]),
    )


def _format_utc_z(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def mint_session(
    out_dir: str | Path,
    *,
    password: str | None = None,
    password_file: str | Path | None = None,
    template_a: str | Path = DEFAULT_TEMPLATE_A,
    rendering_schema: dict[str, Any] | None = None,
    ttl_seconds: int = 3600,
    max_turns: int = 20,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not _is_int(ttl_seconds) or ttl_seconds <= 0:
        raise ValueError("ttl_seconds must be a positive integer")
    if not _is_int(max_turns) or max_turns <= 0:
        raise ValueError("max_turns must be a positive integer")
    if now is not None:
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise ValueError("now must be a timezone-aware datetime")
        issued_dt = now.astimezone(timezone.utc)
    else:
        issued_dt = datetime.now(timezone.utc)

    try:
        passphrase = sealing.resolve_password(
            password, password_file=password_file, allow_prompt=False
        )
    except sealing.PasswordRequiredError as exc:
        raise AttachmentPasswordError(str(exc)) from exc
    except sealing.SealError as exc:
        raise AttachmentFormatError(str(exc)) from exc

    try:
        template_a_text = Path(template_a).read_text(encoding="utf-8")
    except OSError as exc:
        raise AttachmentFormatError(f"cannot read Attachment A: {exc}") from exc
    template_a_metadata = parse_attachment_a(template_a_text)

    secret = secrets.token_bytes(32)
    shares = split_secret(secret)
    nonce = secrets.token_hex(16)
    secret_sha256 = hashlib.sha256(secret).hexdigest()
    issued_at = _format_utc_z(issued_dt)
    expires_dt = issued_dt + timedelta(seconds=ttl_seconds)

    metadata_a = {
        "version": 1,
        "type": ATTACHMENT_A_TYPE,
        "nonce": nonce,
        "share_a": list(shares.share_a),
        "secret_sha256": secret_sha256,
        "core_operators": list(template_a_metadata["core_operators"]),
    }
    metadata_comment = (
        "<!-- dual-key-share-a\n"
        + json.dumps(metadata_a, indent=2)
        + "\n-->"
    )
    attachment_a_text = _ATTACHMENT_A_RE.sub(
        lambda _match: metadata_comment,
        template_a_text,
        count=1,
    )

    schema = (
        copy.deepcopy(rendering_schema)
        if rendering_schema is not None
        else copy.deepcopy(DEFAULT_RENDERING_SCHEMA)
    )
    token_b = {
        "version": 1,
        "type": ATTACHMENT_B_TYPE,
        "nonce": nonce,
        "share_b": list(shares.share_b),
        "issued_at": issued_at,
        "ttl_seconds": ttl_seconds,
        "max_turns": max_turns,
        "allowed_scopes": ["final_answer_only"],
        "redaction_mask": [],
        "anti_leak_ceiling": DEFAULT_LEAK_CEILING,
        "rendering_schema": schema,
    }
    _validate_attachment_b_schema(token_b)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    path_a = out_path / OBSIDIAN_CODEX_FILENAME
    path_b = out_path / AEGIS_SEAL_FILENAME
    path_a.write_text(attachment_a_text, encoding="utf-8", newline="\n")
    try:
        sealing.write_sealed_token(path_b, token_b, passphrase)
    except sealing.SealError as exc:
        raise AttachmentFormatError(
            f"cannot write sealed Attachment B: {exc}"
        ) from exc

    return {
        "status": "OK",
        "protocol_version": PROTOCOL_VERSION,
        "sealed": True,
        "out_dir": str(out_path),
        "obsidian_codex": str(path_a),
        "aegis_seal": str(path_b),
        "nonce": nonce,
        "issued_at": issued_at,
        "expires_at": _format_utc_z(expires_dt),
        "ttl_seconds": ttl_seconds,
        "max_turns": max_turns,
        "scope": "final_answer_only",
        "secret_sha256": secret_sha256,
        "share_lengths": {
            "a": len(shares.share_a),
            "b": len(shares.share_b),
        },
    }


def _cmd_mint_session(args: argparse.Namespace) -> int:
    try:
        now = parse_timestamp(args.now) if args.now else None
        passphrase = sealing.resolve_password(
            password_file=args.password_file, allow_prompt=True
        )
        summary = mint_session(
            args.out_dir,
            password=passphrase,
            template_a=args.template_a,
            ttl_seconds=args.ttl_seconds,
            max_turns=args.max_turns,
            now=now,
        )
    except (GatekeeperError, sealing.SealError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_check_attachments(args: argparse.Namespace) -> int:
    try:
        passphrase = sealing.resolve_password(
            password_file=args.password_file, allow_prompt=True
        )
        attachment_a = load_attachment_a(args.attachment_a)
        attachment_b = load_attachment_b(
            args.attachment_b, password=passphrase
        )
        now = (
            parse_timestamp(args.now)
            if args.now
            else datetime.now(timezone.utc)
        )
        ledger = SessionLedger(args.ledger) if args.ledger else None
        grant = authorize_english(
            attachment_a,
            attachment_b,
            now=now,
            turn=args.turn,
            requested_scope=args.scope,
            ledger=ledger,
        )
    except (GatekeeperError, sealing.SealError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    summary = {
        "status": "OK",
        "nonce": grant.nonce,
        "scope": grant.scope,
        "turn": grant.turn,
        "max_turns": grant.max_turns,
        "turns_remaining": grant.turns_remaining,
        "issued_at": grant.issued_at.isoformat(),
        "expires_at": grant.expires_at.isoformat(),
        "anti_leak_ceiling": grant.anti_leak_ceiling,
        "redaction_terms": len(grant.redaction_mask),
        "secret_verified": True,
    }
    if ledger is not None:
        summary["ledger"] = str(args.ledger)
        summary["turns_used_for_nonce"] = len(
            ledger.used_turns(grant.nonce)
        )
    print(json.dumps(summary, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dual-key deterministic gatekeeper")
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser(
        "check-attachments",
        help=(
            "Validate Obsidian Codex (A) + password-sealed Aegis Seal (B) "
            "and reconstruct the secret in memory"
        ),
    )
    check_parser.add_argument("attachment_a")
    check_parser.add_argument("attachment_b")
    check_parser.add_argument(
        "--password-file",
        help="Path to a one-line file containing the Aegis Seal passphrase",
    )
    check_parser.add_argument("--now", help="ISO-8601 UTC timestamp for TTL checks")
    check_parser.add_argument("--turn", type=int, default=1)
    check_parser.add_argument("--scope", default="final_answer_only")
    check_parser.add_argument(
        "--ledger",
        help="Optional path to a session turn ledger JSON file",
    )
    check_parser.set_defaults(func=_cmd_check_attachments)

    mint_parser = subparsers.add_parser(
        "mint-session",
        help=(
            "Mint a fresh Obsidian Codex (A) and password-sealed Aegis Seal "
            "(B) for a new session"
        ),
    )
    mint_parser.add_argument("--out-dir", required=True)
    mint_parser.add_argument(
        "--password-file",
        help="Path to a one-line file containing the Aegis Seal passphrase",
    )
    mint_parser.add_argument("--ttl-seconds", type=int, default=3600)
    mint_parser.add_argument("--max-turns", type=int, default=20)
    mint_parser.add_argument("--template-a", default=str(DEFAULT_TEMPLATE_A))
    mint_parser.add_argument("--now", help="ISO-8601 UTC timestamp for issued_at")
    mint_parser.set_defaults(func=_cmd_mint_session)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
