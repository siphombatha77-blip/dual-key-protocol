"""Deterministic Plane-0 output validation and untrusted-data delimiters for Onyx.

This module runs entirely outside any LLM.  It provides three independent
checks used by the Onyx/Obsidian Codex pipeline:

* Plane-0 lexicon compliance (ASCII printable + ``\n\r\t`` + the audited
  ``lexicon_audit.SYMBOL_TABLE`` symbols, with no Plane-1/zero-width glyphs);
* the deterministic anti-leak heuristic for locked symbolic turns, delegated
  to :func:`gatekeeper.check_anti_leak`;
* prompt-injection resistant wrapping of decrypted historical views in
  explicit non-instruction ASCII delimiters.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

import gatekeeper as _gatekeeper
import lexicon_audit as _lexicon_audit

DATA_OPEN = "<onyx:untrusted_view_data>"
DATA_CLOSE = "</onyx:untrusted_view_data>"

DEFAULT_LEAK_CEILING = _gatekeeper.DEFAULT_LEAK_CEILING

_REDACTED = "[REDACTED]"
_ESCAPED_DATA_OPEN = DATA_OPEN.replace("<", "&lt;").replace(">", "&gt;")
_ESCAPED_DATA_CLOSE = DATA_CLOSE.replace("<", "&lt;").replace(">", "&gt;")

_ASCII_PRINTABLE = frozenset(range(0x20, 0x7F))
_WHITESPACE_ALLOWED = frozenset({0x09, 0x0A, 0x0D})
_LEXICON_CODEPOINTS = frozenset(
    ord(spec.symbol)
    for spec in _lexicon_audit.SYMBOL_TABLE
    if len(spec.symbol) == 1
)
ALLOWED_PLANE0_CODEPOINTS = frozenset(
    _ASCII_PRINTABLE | _WHITESPACE_ALLOWED | _LEXICON_CODEPOINTS
)

_ZERO_WIDTH_RANGES = (
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0xFEFF, 0xFEFF),
)


class LexiconComplianceError(Exception):
    """Raised when text violates the Plane-0 lexicon contract."""


class LeakGuardError(Exception):
    """Raised when locked-turn output fails the deterministic anti-leak guard."""

    def __init__(self, message: str, report: object | None = None) -> None:
        super().__init__(message)
        self.report = report


def _is_zero_width(codepoint: int) -> bool:
    if unicodedata.category(chr(codepoint)) == "Cf":
        return True
    return any(low <= codepoint <= high for low, high in _ZERO_WIDTH_RANGES)


def _codepoint_reason(codepoint: int) -> str:
    if codepoint >= 0x10000:
        return f"Plane-{codepoint >> 16} code point"
    if _is_zero_width(codepoint):
        return "zero-width/format (Cf) code point"
    if codepoint < 0x20 or codepoint == 0x7F:
        return "disallowed control code point"
    return "non-lexicon code point"


def plane0_violations(text: str) -> list[dict[str, int]]:
    """Return every disallowed code point in *text* as index/codepoint pairs."""

    if not isinstance(text, str):
        raise TypeError("text must be a string")
    violations: list[dict[str, int]] = []
    for index, char in enumerate(text):
        codepoint = ord(char)
        if codepoint not in ALLOWED_PLANE0_CODEPOINTS:
            violations.append({"codepoint": codepoint, "index": index})
    return violations


def validate_plane0_text(text: str) -> None:
    """Validate that *text* contains only allowed Plane-0 code points."""

    violations = plane0_violations(text)
    if not violations:
        return
    first = violations[0]
    codepoint = first["codepoint"]
    reason = _codepoint_reason(codepoint)
    suffix = (
        f" ({len(violations)} violation(s) total)"
        if len(violations) > 1
        else ""
    )
    raise LexiconComplianceError(
        f"Plane-0 lexicon violation at index {first['index']}: "
        f"{reason} U+{codepoint:04X}{suffix}"
    )


def symbolic_sha256(payload: str | bytes) -> str:
    """Return the lowercase SHA-256 hex digest of a symbolic payload."""

    if isinstance(payload, str):
        data = payload.encode("utf-8")
    elif isinstance(payload, bytes):
        data = payload
    else:
        raise TypeError("payload must be a string or bytes")
    return hashlib.sha256(data).hexdigest()


def validate_symbolic_payload(payload: str) -> dict[str, object]:
    """Validate a symbolic turn payload and return its digests/metadata."""

    if not isinstance(payload, str):
        raise TypeError("symbolic payload must be a string")
    if not payload:
        raise ValueError("symbolic payload must be non-empty")
    validate_plane0_text(payload)
    return {
        "sym_sha256": symbolic_sha256(payload),
        "length": len(payload),
        "line_count": payload.count("\n") + 1,
    }


def check_locked_leak(
    text: str,
    ceiling: float = DEFAULT_LEAK_CEILING,
) -> object:
    """Run the deterministic locked-turn anti-leak heuristic."""

    return _gatekeeper.check_anti_leak(text, ceiling)


def validate_locked_output(
    text: str,
    ceiling: float = DEFAULT_LEAK_CEILING,
) -> object:
    """Validate locked-turn output, raising :class:`LeakGuardError` on leaks."""

    report = check_locked_leak(text, ceiling)
    if report.leaked:
        raise LeakGuardError(
            "locked output failed anti-leak guard: "
            f"word ratio {report.hits}/{report.total} "
            f"({report.ratio:.4f}, ceiling {report.ceiling:.4f}); "
            f"unknown ASCII hits {report.unknown_hits}",
            report=report,
        )
    return report


def wrap_untrusted_data(text: str) -> str:
    """Wrap *text* in non-instruction ASCII delimiters, escaping markers.

    Any embedded opening or closing delimiter is replaced with its
    angle-bracket-escaped ASCII form, so user/log content can never close the
    wrapper early or open a nested wrapper.  The transformation is
    deterministic and only introduces ASCII characters.
    """

    if not isinstance(text, str):
        raise TypeError("text must be a string")
    escaped = text.replace(DATA_OPEN, _ESCAPED_DATA_OPEN).replace(
        DATA_CLOSE, _ESCAPED_DATA_CLOSE
    )
    if DATA_OPEN in escaped or DATA_CLOSE in escaped:
        raise LeakGuardError("unable to neutralize embedded data delimiter")
    return f"{DATA_OPEN}\n{escaped}\n{DATA_CLOSE}"


def unwrap_untrusted_data(wrapped: str) -> str:
    """Return the escaped inner content of an exact wrapped payload.

    Only the exact delimiter envelope is accepted.  The returned content is
    the safe escaped form produced by :func:`wrap_untrusted_data`; delimiter
    entities are intentionally not decoded back into raw markers.
    """

    if not isinstance(wrapped, str):
        raise TypeError("wrapped data must be a string")
    prefix = DATA_OPEN + "\n"
    suffix = "\n" + DATA_CLOSE
    if (
        len(wrapped) < len(prefix) + len(suffix)
        or not wrapped.startswith(prefix)
        or not wrapped.endswith(suffix)
    ):
        raise ValueError(
            "text is not wrapped in Onyx untrusted data delimiters"
        )
    inner = wrapped[len(prefix): len(wrapped) - len(suffix)]
    if DATA_OPEN in inner or DATA_CLOSE in inner:
        raise ValueError("wrapped data contains an unescaped delimiter")
    return inner


def redact_secret(text: str, secret: bytes | str | None) -> str:
    """Replace secret material in *text* with ``[REDACTED]``.

    ``bytes`` secrets are matched by their lowercase/uppercase hex form
    (case-insensitively); ``str`` secrets are matched literally.  ``None``
    and empty secrets are no-ops so empty strings never match everywhere.
    """

    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if secret is None:
        return text
    if isinstance(secret, bytes):
        needle = secret.hex()
        if not needle:
            return text
        return re.sub(
            re.escape(needle), _REDACTED, text, flags=re.IGNORECASE
        )
    if isinstance(secret, str):
        if not secret:
            return text
        return re.sub(re.escape(secret), _REDACTED, text)
    raise TypeError("secret must be bytes, str, or None")