"""Zero-backdoor offline 2-of-3 SLIP-0039 master-key recovery.

This module is intentionally standalone and CLI-only: it must never be imported
or exposed by the MCP server. It splits a 256-bit master key into three
human-readable SLIP-0039 mnemonic shares (threshold 2) and restores the key
from any two shares. There is no cloud escrow, passphrase recovery backdoor,
logging, or file output.
"""

from __future__ import annotations

import hashlib
import hmac
import sys
from dataclasses import dataclass, field
from typing import Sequence

from shamir_mnemonic import Share, combine_mnemonics, generate_mnemonics

SHARE_COUNT = 3
THRESHOLD = 2
SECRET_BYTES = 32

_FINGERPRINT_DOMAIN = "onyx-slip39-set-v1"


class RecoveryError(Exception):
    """Base exception for recovery failures."""


class RecoveryFormatError(RecoveryError):
    """Invalid caller-supplied format, type, or metadata."""


class RecoveryTtyError(RecoveryError):
    """Recovery card emission was attempted without a local interactive TTY."""


class RecoveryShareError(RecoveryError):
    """Invalid, insufficient, mixed, or uncombinable recovery shares."""


def wipe_buffer(buf: bytearray | None) -> None:
    """Best-effort overwrite of a mutable buffer with zero bytes.

    The buffer length is preserved. ``None`` is a no-op.
    """
    if buf is None:
        return
    try:
        if isinstance(buf, bytearray):
            buf[:] = bytes(len(buf))
            return
        if isinstance(buf, memoryview) and not buf.readonly:
            nbytes = buf.nbytes
            if nbytes:
                buf[:] = bytes(nbytes)
    except Exception:
        return


@dataclass(frozen=True)
class RecoveryCard:
    """One printable recovery card. Its mnemonic is excluded from repr."""

    index: int
    mnemonic: str = field(repr=False)
    vault_id: str | None
    set_fingerprint: str
    share_count: int
    threshold: int

    def __repr__(self) -> str:
        return (
            "RecoveryCard("
            f"index={self.index!r}, "
            "mnemonic='<redacted>', "
            f"vault_id={self.vault_id!r}, "
            f"set_fingerprint={self.set_fingerprint!r}, "
            f"share_count={self.share_count!r}, "
            f"threshold={self.threshold!r})"
        )


def _validate_vault_id(vault_id: object) -> str | None:
    if vault_id is None:
        return None
    if not isinstance(vault_id, str):
        raise RecoveryFormatError("vault_id must be a non-empty string")
    stripped = vault_id.strip()
    if not stripped or "\n" in stripped or "\r" in stripped:
        raise RecoveryFormatError("vault_id must be a non-empty single-line string")
    return stripped


def _identifier_token(identifier: object) -> str:
    if isinstance(identifier, int) and not isinstance(identifier, bool):
        return str(identifier)
    if isinstance(identifier, (bytes, bytearray)):
        return bytes(identifier).hex()
    return str(identifier)


def _fingerprint_from_share(share: Share) -> str:
    try:
        payload = "|".join(
            (
                _FINGERPRINT_DOMAIN,
                f"identifier={_identifier_token(share.identifier)}",
                f"group_count={int(share.group_count)}",
                f"group_threshold={int(share.group_threshold)}",
                f"member_threshold={int(share.member_threshold)}",
                f"iteration_exponent={int(share.iteration_exponent)}",
            )
        )
    except Exception:
        raise RecoveryShareError("invalid recovery share metadata") from None
    return hashlib.sha256(payload.encode("ascii")).hexdigest()[:12]


def _set_identity(share: Share) -> tuple[object, ...]:
    try:
        return (
            _identifier_token(share.identifier),
            int(share.group_index),
            int(share.group_count),
            int(share.group_threshold),
            int(share.member_threshold),
            int(share.iteration_exponent),
            bool(share.extendable),
        )
    except Exception:
        raise RecoveryShareError("invalid recovery share metadata") from None


def _validate_share_metadata(share: Share) -> None:
    try:
        if int(share.group_count) != 1 or int(share.group_threshold) != 1:
            raise RecoveryShareError("unsupported recovery share group parameters")
        if int(share.group_index) != 0:
            raise RecoveryShareError("unsupported recovery share group index")
        if int(share.member_threshold) != THRESHOLD:
            raise RecoveryShareError("recovery share threshold is not 2-of-3")
        if not (0 <= int(share.index) < SHARE_COUNT):
            raise RecoveryShareError("recovery share index is out of range")
    except RecoveryError:
        raise
    except Exception:
        raise RecoveryShareError("invalid recovery share metadata") from None


def _normalize_mnemonic(mnemonic: object) -> str:
    if not isinstance(mnemonic, str):
        raise RecoveryFormatError("recovery share must be a string")
    normalized = " ".join(mnemonic.strip().lower().split())
    if not normalized:
        raise RecoveryFormatError("recovery share must not be empty")
    return normalized


def _parse_share(normalized: str) -> tuple[Share, str]:
    try:
        share = Share.from_mnemonic(normalized)
        canonical = share.mnemonic()
    except Exception:
        raise RecoveryShareError("invalid recovery share") from None
    return share, canonical


def _coerce_sequence(mnemonics: object) -> list[object]:
    if isinstance(mnemonics, (str, bytes, bytearray, memoryview)):
        raise RecoveryFormatError("mnemonics must be a sequence of recovery shares")
    if not isinstance(mnemonics, Sequence):
        raise RecoveryFormatError("mnemonics must be a sequence of recovery shares")
    return list(mnemonics)


def set_fingerprint_from_mnemonics(mnemonics: Sequence[str]) -> str:
    """Return the non-secret set fingerprint for one or more valid shares.

    Parsing every supplied share also detects mixed sets: shares that do not
    share the same SLIP-0039 set metadata raise ``RecoveryShareError``.
    """
    items = _coerce_sequence(mnemonics)
    if not items:
        raise RecoveryFormatError("at least one recovery share is required")
    identity = None
    fingerprint = None
    for item in items:
        normalized = _normalize_mnemonic(item)
        share, _canonical = _parse_share(normalized)
        _validate_share_metadata(share)
        current_identity = _set_identity(share)
        current_fingerprint = _fingerprint_from_share(share)
        if identity is None:
            identity = current_identity
            fingerprint = current_fingerprint
        elif current_identity != identity or not hmac.compare_digest(
            str(fingerprint), current_fingerprint
        ):
            raise RecoveryShareError("recovery shares belong to different sets")
    # fingerprint is assigned on the first iteration because items is non-empty.
    return str(fingerprint)


def _parse_share_set(
    mnemonics: Sequence[str],
) -> tuple[list[Share], list[str], str]:
    items = _coerce_sequence(mnemonics)
    if len(items) not in (THRESHOLD, SHARE_COUNT):
        raise RecoveryShareError("exactly 2 or 3 recovery shares are required")

    shares: list[Share] = []
    canonical_mnemonics: list[str] = []
    identity = None
    fingerprint = None
    indices: set[int] = set()

    for item in items:
        normalized = _normalize_mnemonic(item)
        share, canonical = _parse_share(normalized)
        _validate_share_metadata(share)
        current_identity = _set_identity(share)
        current_fingerprint = _fingerprint_from_share(share)
        if identity is None:
            identity = current_identity
            fingerprint = current_fingerprint
        elif current_identity != identity or not hmac.compare_digest(
            str(fingerprint), current_fingerprint
        ):
            raise RecoveryShareError("recovery shares belong to different sets")
        member_index = int(share.index)
        if member_index in indices:
            raise RecoveryShareError("duplicate recovery share provided")
        indices.add(member_index)
        shares.append(share)
        canonical_mnemonics.append(canonical)

    return shares, canonical_mnemonics, str(fingerprint)


def split_master_key(
    k_master: bytes, *, vault_id: str | None = None
) -> tuple[RecoveryCard, ...]:
    """Split a 256-bit master key into three 33-word 2-of-3 recovery cards."""
    if isinstance(k_master, bool) or not isinstance(
        k_master, (bytes, bytearray, memoryview)
    ):
        raise RecoveryFormatError("k_master must be 32 bytes")
    try:
        secret_bytes = bytes(k_master)
    except Exception:
        raise RecoveryFormatError("k_master must be 32 bytes") from None
    if len(secret_bytes) != SECRET_BYTES:
        raise RecoveryFormatError("k_master must be exactly 32 bytes")

    normalized_vault_id = _validate_vault_id(vault_id)

    secret_buf = bytearray(secret_bytes)
    try:
        try:
            groups = generate_mnemonics(
                1, [(THRESHOLD, SHARE_COUNT)], secret_buf
            )
        except Exception:
            raise RecoveryError("failed to split master key into recovery shares") from None
        finally:
            wipe_buffer(secret_buf)

        if (
            not isinstance(groups, (list, tuple))
            or len(groups) != 1
            or not isinstance(groups[0], (list, tuple))
            or len(groups[0]) != SHARE_COUNT
        ):
            raise RecoveryError("unexpected recovery share output")

        raw_mnemonics = list(groups[0])
        if not all(isinstance(item, str) and item for item in raw_mnemonics):
            raise RecoveryError("unexpected recovery share output")

        shares, canonical_mnemonics, fingerprint = _parse_share_set(raw_mnemonics)
        ordered = sorted(
            zip(shares, canonical_mnemonics),
            key=lambda pair: int(pair[0].index),
        )
        if [int(share.index) for share, _ in ordered] != [0, 1, 2]:
            raise RecoveryError("unexpected recovery share indices")

        return tuple(
            RecoveryCard(
                index=index,
                mnemonic=mnemonic,
                vault_id=normalized_vault_id,
                set_fingerprint=fingerprint,
                share_count=SHARE_COUNT,
                threshold=THRESHOLD,
            )
            for index, (_share, mnemonic) in enumerate(ordered, start=1)
        )
    finally:
        wipe_buffer(secret_buf)


def restore_master_key(
    mnemonics: Sequence[str],
    *,
    vault_id: str | None = None,
    expected_fingerprint: str | None = None,
) -> bytes:
    """Restore the 256-bit master key from any two valid 2-of-3 shares.

    If three shares from the same set are supplied, the third is ignored for
    combination after all three are validated. ``vault_id`` is validated but is
    only a card header label: shares do not carry it, so it cannot be verified
    against the shares. ``expected_fingerprint`` is verified against the
    non-secret fingerprint derived from the parsed share set metadata.
    """
    if vault_id is not None:
        _validate_vault_id(vault_id)

    expected = None
    if expected_fingerprint is not None:
        if not isinstance(expected_fingerprint, str):
            raise RecoveryFormatError(
                "expected_fingerprint must be a non-empty string"
            )
        expected = expected_fingerprint.strip().lower()
        if not expected:
            raise RecoveryFormatError(
                "expected_fingerprint must be a non-empty string"
            )

    _shares, canonical_mnemonics, fingerprint = _parse_share_set(mnemonics)

    if expected is not None and not hmac.compare_digest(fingerprint, expected):
        raise RecoveryShareError(
            "recovery share set fingerprint does not match expected fingerprint"
        )

    selected = canonical_mnemonics[:THRESHOLD]
    combined_buf: bytearray | None = None
    try:
        try:
            combined = combine_mnemonics(selected)
        except Exception:
            raise RecoveryShareError("could not combine recovery shares") from None
        if not isinstance(combined, (bytes, bytearray)):
            raise RecoveryShareError("invalid recovered secret")
        combined_buf = bytearray(combined)
        if len(combined_buf) != SECRET_BYTES:
            raise RecoveryShareError("invalid recovered secret length")
        return bytes(combined_buf)
    finally:
        wipe_buffer(combined_buf)


def verify_share_set(mnemonics: Sequence[str]) -> dict[str, object]:
    """Validate 2 or 3 shares and return non-secret set metadata only.

    Raises a typed ``RecoveryError`` subclass on invalid, mixed, duplicate, or
    wrong-parameter shares. Never combines or returns secret material.
    """
    shares, _canonical_mnemonics, fingerprint = _parse_share_set(mnemonics)
    first = shares[0]
    return {
        "valid": True,
        "fingerprint": fingerprint,
        "identifier": _identifier_token(first.identifier),
        "share_indices": [int(share.index) + 1 for share in shares],
        "share_count": SHARE_COUNT,
        "threshold": THRESHOLD,
        "member_threshold": int(first.member_threshold),
        "group_count": int(first.group_count),
        "group_threshold": int(first.group_threshold),
        "iteration_exponent": int(first.iteration_exponent),
        "extendable": bool(first.extendable),
    }


def _is_tty(stream: object) -> bool:
    try:
        isatty = getattr(stream, "isatty", None)
        if not callable(isatty):
            return False
        return bool(isatty())
    except Exception:
        return False


def require_local_tty(stdin=None, stdout=None) -> None:
    """Require both stdin and stdout to be local interactive TTYs."""
    stdin_obj = sys.stdin if stdin is None else stdin
    stdout_obj = sys.stdout if stdout is None else stdout
    if not (_is_tty(stdin_obj) and _is_tty(stdout_obj)):
        raise RecoveryTtyError(
            "Recovery cards are local-terminal-only: both stdin and stdout must be "
            "interactive TTYs. Refusing to emit recovery shares to non-TTY/piped output."
        )


def format_card(card: RecoveryCard) -> str:
    """Format one recovery card for local terminal display only."""
    if not isinstance(card, RecoveryCard):
        raise RecoveryFormatError("card must be a RecoveryCard")
    if not isinstance(card.mnemonic, str) or not card.mnemonic:
        raise RecoveryFormatError("recovery card mnemonic is missing")
    if not isinstance(card.index, int) or isinstance(card.index, bool):
        raise RecoveryFormatError("recovery card index is invalid")
    if not (1 <= card.index <= card.share_count):
        raise RecoveryFormatError("recovery card index is out of range")
    vault_label = card.vault_id if card.vault_id else "(not provided)"
    return "\n".join(
        (
            "============================================================",
            "ONYX RECOVERY CARD",
            "============================================================",
            f"Share index:       {card.index} of {card.share_count}",
            f"Threshold:         {card.threshold} of {card.share_count} shares required",
            f"Set fingerprint:   {card.set_fingerprint}",
            f"Vault ID:          {vault_label}",
            "------------------------------------------------------------",
            f"RECOVERY MNEMONIC ({len(card.mnemonic.split())} words - keep secret, type exactly):",
            card.mnemonic,
            "------------------------------------------------------------",
            "SECURITY WARNINGS:",
            "- Keep this card offline: paper or metal in a safe location, or an offline password manager.",
            "- Never share these words, photograph them, or store them in cloud notes, chat, or logs.",
            "- Any single share reveals no secret; any 2 of 3 shares restore the master key.",
            "============================================================",
        )
    )


def print_recovery_cards(
    cards: Sequence[RecoveryCard], *, stream=None, require_tty: bool = True
) -> None:
    """Print recovery cards to a local TTY (or an explicitly supplied stream)."""
    card_tuple = tuple(cards)
    if not card_tuple:
        raise RecoveryFormatError("no recovery cards to print")
    for card in card_tuple:
        if not isinstance(card, RecoveryCard):
            raise RecoveryFormatError("cards must contain RecoveryCard values")

    stream_obj = sys.stdout if stream is None else stream
    if require_tty:
        require_local_tty(stdout=stream_obj)

    rendered = "\n\n".join(format_card(card) for card in card_tuple) + "\n"
    stream_obj.write(rendered)
    flush = getattr(stream_obj, "flush", None)
    if callable(flush):
        try:
            flush()
        except Exception:
            pass