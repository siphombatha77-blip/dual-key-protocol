"""Zero-cost cross-tokenizer Plane-0 atomicity audit for Onyx v1.0.

This module implements the Phase 3A audit contract from the v1.0 strategy
document:

* Plane-0 precheck over all 60 audited Obsidian Codex glyphs (defaulting to
  the frozen v1.0 lexicon from ``onyx.codex.lexicon_v1``), rejecting any
  Plane-1 (four-byte UTF-8) glyph, zero-width/format code point, or other
  non-Plane-0 code point before any tokenizer probe runs.
* Local exact DeepSeek tokenizer inspection (isolated length == 1 and
  contextual ``x{g}y`` length == 3) using an optional ``tokenizers`` import.
  No estimator fallback is used; a missing tokenizer is an unavailability
  error, never a silent pass.
* Anthropic free ``messages.count_tokens`` differential probe with a 10x
  repetition delta: accept a glyph when
  ``(probe - base) / repeats <= TOKENIZER_MAX_AVG_TOKENS`` and positive.
* Gemini free ``models.countTokens`` differential probe with the identical
  10x repetition delta against the configured model.
* A deterministic, JSON-serializable orchestrator report and pruning helper.

Model names are configurable via arguments, CLI flags, or the
``ONYX_ANTHROPIC_MODEL`` / ``ONYX_GEMINI_MODEL`` environment variables. Defaults
are ``ANTHROPIC_MODEL = "claude-opus-5-6"`` (per the plan) and
``GEMINI_MODEL = "gemini-4-neon"`` (the Gemini 4 target named in the strategy
document; pass ``gemini-3.8-flash`` explicitly when auditing that model).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import lexicon_audit as _lexicon_audit
from onyx.codex import anti_leak as _anti_leak
from onyx.codex import lexicon_v1 as _lexicon_v1

CORE_OPERATORS: tuple[str, ...] = tuple(_lexicon_v1.V1_CORE_OPERATORS)
SYMBOL_TABLE = _lexicon_v1.V1_SYMBOL_TABLE
PLANE0_GLYPHS: tuple[str, ...] = tuple(_lexicon_v1.V1_GLYPHS)
LEXICON_SYMBOLS: tuple[str, ...] = PLANE0_GLYPHS
GLYPHS: tuple[str, ...] = PLANE0_GLYPHS
_V1_GLYPH_SET: frozenset[str] = frozenset(PLANE0_GLYPHS)

TOKENIZER_MAX_AVG_TOKENS = 1.1
DELTA_REPEATS = 10
ANTHROPIC_MODEL = "claude-opus-5-6"
GEMINI_MODEL = "gemini-4-neon"
DEEPSEEK_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash-1214"
DEEPSEEK_TOKENIZER_ENV = "DEEPSEEK_TOKENIZER_JSON"
ANTHROPIC_MODEL_ENV = "ONYX_ANTHROPIC_MODEL"
GEMINI_MODEL_ENV = "ONYX_GEMINI_MODEL"

DEEPSEEK_TOKENIZER_CANDIDATES: tuple[str, ...] = (
    "static/tokenizers/v41/tokenizer.json",
    "deepseek-recipe/static/tokenizers/v41/tokenizer.json",
    "tokenizers/deepseek-v4.1-flash-1214/tokenizer.json",
    "tokenizers/deepseek-ai/DeepSeek-V4.1-Flash-1214/tokenizer.json",
    "bpe-tokenizer/tokenizer.json",
    "tokenizer.json",
)

_ZERO_WIDTH_RANGES = (
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0xFEFF, 0xFEFF),
)

_ANTHROPIC_COUNT_KEYS = ("input_tokens", "total_tokens", "count")
_GEMINI_COUNT_KEYS = ("total_tokens", "totalTokens", "input_tokens", "count")


class TokenizerAuditError(Exception):
    """Base error for cross-tokenizer audit failures."""


class TokenizerUnavailableError(TokenizerAuditError):
    """A required tokenizer, SDK, credential, or local file is unavailable."""


class TokenizerProbeError(TokenizerAuditError):
    """A tokenizer probe failed or returned an unusable response."""


def _resolve_glyphs(glyphs: Iterable[str] | str | None) -> tuple[Any, ...]:
    if glyphs is None:
        return PLANE0_GLYPHS
    if isinstance(glyphs, (bytes, bytearray)):
        raise TokenizerAuditError("glyphs must be an iterable of glyph strings")
    if isinstance(glyphs, str):
        return tuple(glyphs)
    try:
        return tuple(glyphs)
    except TypeError as exc:
        raise TokenizerAuditError(
            "glyphs must be an iterable of glyph strings"
        ) from exc


def _is_zero_width(codepoint: int) -> bool:
    if unicodedata.category(chr(codepoint)) == "Cf":
        return True
    return any(low <= codepoint <= high for low, high in _ZERO_WIDTH_RANGES)


def _explicit_glyph_codepoint_reason(codepoint: int) -> str | None:
    if codepoint > 0xFFFF:
        plane = codepoint >> 16
        utf8_len = len(chr(codepoint).encode("utf-8"))
        return (
            f"Plane-{plane} {utf8_len}-byte UTF-8 code point is forbidden"
        )
    if _is_zero_width(codepoint):
        return "zero-width/format (Cf) code point is forbidden"
    if codepoint < 0x20 or codepoint == 0x7F:
        return "control code point is forbidden"
    return None

def plane0_glyph_violations(
    glyphs: Iterable[str] | str | None = None,
    *,
    text: str | None = None,
) -> list[dict[str, Any]]:
    """Return Plane-0 hard-gate violations for the supplied glyphs.

    Defaults to all 60 audited ``lexicon_audit.SYMBOL_TABLE`` glyphs.  Each
    glyph must be one BMP code point accepted by
    :func:`onyx.codex.anti_leak.validate_plane0_text` and must not be a
    Plane-1/four-byte glyph or a zero-width/format character.  Passing
    ``text=`` validates each character of that text instead.
    """

    check_duplicates = text is None
    if text is not None:
        if glyphs is not None:
            raise TokenizerAuditError("pass either glyphs or text, not both")
        if not isinstance(text, str):
            raise TokenizerAuditError("text must be a string")
        glyphs = text
    resolved = _resolve_glyphs(glyphs)
    violations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, glyph in enumerate(resolved):
        if not isinstance(glyph, str):
            violations.append(
                {
                    "index": index,
                    "glyph": None,
                    "value_type": type(glyph).__name__,
                    "codepoint": None,
                    "codepoint_hex": None,
                    "reason": "glyph entry is not a string",
                }
            )
            continue
        if len(glyph) != 1:
            violations.append(
                {
                    "index": index,
                    "glyph": glyph,
                    "value_type": "str",
                    "codepoint": None,
                    "codepoint_hex": None,
                    "reason": "glyph entry must be exactly one Unicode code point",
                }
            )
            continue
        codepoint = ord(glyph)
        reason = _explicit_glyph_codepoint_reason(codepoint)
        if reason is None:
            try:
                _anti_leak.validate_plane0_text(glyph)
            except _anti_leak.LexiconComplianceError:
                if glyph not in _V1_GLYPH_SET:
                    reason = (
                        "code point rejected by the Plane-0 anti-leak validator"
                    )
        if reason is None and check_duplicates and glyph in seen:
            reason = "duplicate glyph in glyph list"
        seen.add(glyph)
        if reason is not None:
            violations.append(
                {
                    "index": index,
                    "glyph": glyph,
                    "value_type": "str",
                    "codepoint": codepoint,
                    "codepoint_hex": f"U+{codepoint:04X}",
                    "reason": reason,
                }
            )
    return violations


def validate_glyph_list(
    glyphs: Iterable[str] | str | None = None,
) -> tuple[str, ...]:
    """Validate and return a glyph tuple, raising on any Plane-0 hard-gate hit."""

    resolved = _resolve_glyphs(glyphs)
    violations = plane0_glyph_violations(resolved)
    if violations:
        first = violations[0]
        suffix = (
            f" ({len(violations)} violation(s) total)"
            if len(violations) > 1
            else ""
        )
        raise TokenizerAuditError(
            "Plane-0 glyph precheck failed at index "
            f"{first['index']}: {first['reason']} "
            f"{first['codepoint_hex'] or first['glyph']!r}{suffix}"
        )
    if not resolved:
        raise TokenizerAuditError("Plane-0 glyph list must not be empty")
    return tuple(resolved)


def plane0_precheck(
    glyphs: Iterable[str] | str | None = None,
) -> dict[str, Any]:
    """Return a deterministic Plane-0 precheck report for the glyph list."""

    resolved = _resolve_glyphs(glyphs)
    violations = plane0_glyph_violations(resolved)
    lexicon_report = _lexicon_audit.audit()
    errors = list(lexicon_report.get("errors", []))
    if not resolved:
        errors.append("glyph list is empty")
    if glyphs is None and len(resolved) != len(PLANE0_GLYPHS):
        errors.append(
            f"expected {len(PLANE0_GLYPHS)} Plane-0 glyphs, got {len(resolved)}"
        )
    lexicon_passed = bool(lexicon_report.get("passed"))
    passed = lexicon_passed and not violations and not errors
    all_strings = all(isinstance(glyph, str) for glyph in resolved)
    return {
        "passed": passed,
        "glyph_count": len(resolved),
        "expected_glyph_count": len(PLANE0_GLYPHS),
        "lexicon_audit_passed": lexicon_passed,
        "lexicon_audit_errors": list(lexicon_report.get("errors", [])),
        "core_operator_count": len(CORE_OPERATORS),
        "violations": violations,
        "errors": errors,
        "glyphs": list(resolved) if all_strings else None,
    }


def _candidate_roots() -> tuple[Path, ...]:
    roots = [Path.cwd()]
    repo_root = Path(__file__).resolve().parents[2]
    if repo_root not in roots:
        roots.append(repo_root)
    return tuple(roots)


def resolve_deepseek_tokenizer_path(
    tokenizer_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Locate the local DeepSeek ``tokenizer.json`` or raise unavailable."""

    if tokenizer_path is not None and str(tokenizer_path).strip():
        candidate = Path(tokenizer_path).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        raise TokenizerUnavailableError(
            "DeepSeek tokenizer.json was not found at the explicit path: "
            f"{tokenizer_path}"
        )

    env_path = os.environ.get(DEEPSEEK_TOKENIZER_ENV)
    if env_path and env_path.strip():
        candidate = Path(env_path).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        raise TokenizerUnavailableError(
            f"{DEEPSEEK_TOKENIZER_ENV} does not point to an existing "
            "tokenizer.json file"
        )

    searched: list[Path] = []
    for root in _candidate_roots():
        for relative in DEEPSEEK_TOKENIZER_CANDIDATES:
            candidate = root / relative
            if candidate in searched:
                continue
            searched.append(candidate)
            if candidate.is_file():
                return candidate.resolve()

    raise TokenizerUnavailableError(
        "DeepSeek tokenizer.json was not found. Pass --deepseek-tokenizer PATH "
        f"or set {DEEPSEEK_TOKENIZER_ENV}. Searched: "
        + ", ".join(str(path) for path in searched)
    )

def _load_hf_tokenizer(path: Path) -> Any:
    try:
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise TokenizerUnavailableError(
            "DeepSeek local exact audit requires the optional 'tokenizers' "
            "package (install with: pip install tokenizers). No estimator "
            "fallback is used."
        ) from exc
    try:
        return Tokenizer.from_file(str(path))
    except Exception as exc:
        raise TokenizerProbeError(
            f"failed to load DeepSeek tokenizer file {path.name}: "
            f"{type(exc).__name__}"
        ) from exc


def _encode_ids(tokenizer: Any, text: str, *, glyph: str) -> list[int]:
    try:
        encoding = tokenizer.encode(text, add_special_tokens=False)
    except TokenizerAuditError:
        raise
    except Exception as exc:
        raise TokenizerProbeError(
            f"DeepSeek tokenizer encode failed for glyph {glyph!r}: "
            f"{type(exc).__name__}"
        ) from exc
    if hasattr(encoding, "ids"):
        ids = encoding.ids
    elif isinstance(encoding, Mapping) and "ids" in encoding:
        ids = encoding["ids"]
    elif isinstance(encoding, (list, tuple)):
        ids = encoding
    else:
        raise TokenizerProbeError(
            "DeepSeek tokenizer encode returned an unsupported encoding object"
        )
    if not isinstance(ids, (list, tuple)):
        raise TokenizerProbeError(
            "DeepSeek tokenizer encode returned non-sequence token ids"
        )
    normalized: list[int] = []
    for token_id in ids:
        if isinstance(token_id, bool) or not isinstance(token_id, int):
            raise TokenizerProbeError(
                "DeepSeek tokenizer encode returned a non-integer token id"
            )
        normalized.append(token_id)
    return normalized


def audit_deepseek_tokenizer(
    tokenizer_path: str | os.PathLike[str] | None = None,
    *,
    glyphs: Iterable[str] | str | None = None,
    tokenizer: Any | None = None,
    loader: Callable[[Path], Any] | None = None,
) -> dict[str, Any]:
    """Run the local exact isolated/contextual DeepSeek atomicity audit."""

    glyph_list = validate_glyph_list(glyphs)
    resolved_path: Path | None = None
    if tokenizer is None:
        resolved_path = resolve_deepseek_tokenizer_path(tokenizer_path)
        load = loader or _load_hf_tokenizer
        tokenizer = load(resolved_path)
    elif tokenizer_path is not None and str(tokenizer_path).strip():
        candidate = Path(tokenizer_path).expanduser()
        resolved_path = candidate.resolve() if candidate.exists() else candidate

    entries: list[dict[str, Any]] = []
    failures: list[str] = []
    for glyph in glyph_list:
        isolated_ids = _encode_ids(tokenizer, glyph, glyph=glyph)
        contextual_ids = _encode_ids(
            tokenizer, f"x{glyph}y", glyph=glyph
        )
        isolated_ok = len(isolated_ids) == 1
        contextual_ok = len(contextual_ids) == 3
        reasons: list[str] = []
        if not isolated_ok:
            reasons.append(
                "isolated glyph encoded to "
                f"{len(isolated_ids)} token(s); expected 1"
            )
        if not contextual_ok:
            reasons.append(
                f'contextual "x{glyph}y" encoded to '
                f"{len(contextual_ids)} token(s); expected 3"
            )
        passed = isolated_ok and contextual_ok
        if not passed:
            failures.append(glyph)
        entries.append(
            {
                "glyph": glyph,
                "codepoint": f"U+{ord(glyph):04X}",
                "token_id": isolated_ids[0] if isolated_ok else None,
                "isolated_ids": isolated_ids,
                "contextual_ids": contextual_ids,
                "isolated_len": len(isolated_ids),
                "contextual_len": len(contextual_ids),
                "isolated_ok": isolated_ok,
                "contextual_ok": contextual_ok,
                "passed": passed,
                "reasons": reasons,
            }
        )

    passed = not failures
    return {
        "tokenizer": "deepseek",
        "model": DEEPSEEK_MODEL,
        "method": "local_tokenizer_exact",
        "path": str(resolved_path) if resolved_path is not None else None,
        "passed": passed,
        "status": "passed" if passed else "failed",
        "glyph_count": len(glyph_list),
        "failures": failures,
        "glyphs": entries,
    }


def _validate_repeats(repeats: int) -> int:
    if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats <= 0:
        raise TokenizerAuditError("repeats must be a positive integer")
    return repeats


def _call_counter(
    count_tokens: Callable[..., Any],
    *,
    tokenizer: str,
    call_kwargs: dict[str, Any],
    count_keys: tuple[str, ...],
) -> int:
    if not callable(count_tokens):
        raise TokenizerProbeError(f"{tokenizer} count_tokens probe is not callable")
    try:
        raw = count_tokens(**call_kwargs)
    except TokenizerAuditError:
        raise
    except Exception as exc:
        raise TokenizerProbeError(
            f"{tokenizer} count_tokens probe call failed: {type(exc).__name__}"
        ) from exc
    return _coerce_count(raw, tokenizer=tokenizer, count_keys=count_keys)


def _coerce_count(
    value: Any,
    *,
    tokenizer: str,
    count_keys: tuple[str, ...],
) -> int:
    if isinstance(value, bool):
        raise TokenizerProbeError(
            f"{tokenizer} count_tokens probe returned a boolean"
        )
    if isinstance(value, int):
        if value < 0:
            raise TokenizerProbeError(
                f"{tokenizer} count_tokens probe returned a negative count"
            )
        return value
    if isinstance(value, Mapping):
        for key in count_keys:
            if key in value:
                return _coerce_count(
                    value[key], tokenizer=tokenizer, count_keys=()
                )
        raise TokenizerProbeError(
            f"{tokenizer} count_tokens probe response has no count field"
        )
    for key in count_keys:
        if hasattr(value, key):
            return _coerce_count(
                getattr(value, key), tokenizer=tokenizer, count_keys=()
            )
    raise TokenizerProbeError(
        f"{tokenizer} count_tokens probe returned an unsupported response type "
        f"({type(value).__name__})"
    )

def _delta_within_threshold(delta_total: int, repeats: int) -> bool:
    threshold = Decimal(str(TOKENIZER_MAX_AVG_TOKENS)) * repeats
    return Decimal(delta_total) <= threshold


def _evaluate_delta(
    *,
    glyph: str,
    base: int,
    probe: int,
    repeats: int,
) -> dict[str, Any]:
    delta_total = probe - base
    avg_tokens = delta_total / repeats
    reasons: list[str] = []
    if delta_total <= 0:
        reasons.append("non-positive per-glyph token delta")
    if not _delta_within_threshold(delta_total, repeats):
        reasons.append(
            f"average {avg_tokens:.6g} tokens/glyph exceeds threshold "
            f"{TOKENIZER_MAX_AVG_TOKENS}"
        )
    passed = not reasons
    return {
        "glyph": glyph,
        "codepoint": f"U+{ord(glyph):04X}",
        "base": base,
        "probe": probe,
        "delta_total": delta_total,
        "delta": avg_tokens,
        "avg_tokens": avg_tokens,
        "passed": passed,
        "reasons": reasons,
    }


def _audit_differential_counter(
    *,
    tokenizer_name: str,
    count_tokens: Callable[..., Any],
    model: str,
    glyphs: Iterable[str] | str | None,
    repeats: int,
    call_kwargs_factory: Callable[[str, str], dict[str, Any]],
    count_keys: tuple[str, ...],
    endpoint: str,
    method: str,
) -> dict[str, Any]:
    glyph_list = validate_glyph_list(glyphs)
    repeat_count = _validate_repeats(repeats)
    base = _call_counter(
        count_tokens,
        tokenizer=tokenizer_name,
        call_kwargs=call_kwargs_factory(model, "A B"),
        count_keys=count_keys,
    )
    entries: list[dict[str, Any]] = []
    failures: list[str] = []
    for glyph in glyph_list:
        probe_text = "A" + (" " + glyph) * repeat_count + " B"
        probe = _call_counter(
            count_tokens,
            tokenizer=tokenizer_name,
            call_kwargs=call_kwargs_factory(model, probe_text),
            count_keys=count_keys,
        )
        entry = _evaluate_delta(
            glyph=glyph,
            base=base,
            probe=probe,
            repeats=repeat_count,
        )
        entry["model"] = model
        entries.append(entry)
        if not entry["passed"]:
            failures.append(glyph)

    passed = not failures
    return {
        "tokenizer": tokenizer_name,
        "model": model,
        "method": method,
        "endpoint": endpoint,
        "base": base,
        "base_count": base,
        "base_text": "A B",
        "repeats": repeat_count,
        "threshold": TOKENIZER_MAX_AVG_TOKENS,
        "passed": passed,
        "status": "passed" if passed else "failed",
        "glyph_count": len(glyph_list),
        "failures": failures,
        "glyphs": entries,
    }


def audit_anthropic_count_tokens(
    count_tokens: Callable[..., Any],
    *,
    model: str = ANTHROPIC_MODEL,
    glyphs: Iterable[str] | str | None = None,
    repeats: int = DELTA_REPEATS,
) -> dict[str, Any]:
    """Run the free Anthropic ``messages.count_tokens`` differential probe.

    ``count_tokens`` is called as
    ``count_tokens(model=model, messages=[{"role": "user", "content": text}])``
    and may return an integer or an object/mapping carrying ``input_tokens``.
    """

    def kwargs_factory(call_model: str, text: str) -> dict[str, Any]:
        return {
            "model": call_model,
            "messages": [{"role": "user", "content": text}],
        }

    return _audit_differential_counter(
        tokenizer_name="anthropic",
        count_tokens=count_tokens,
        model=model,
        glyphs=glyphs,
        repeats=repeats,
        call_kwargs_factory=kwargs_factory,
        count_keys=_ANTHROPIC_COUNT_KEYS,
        endpoint="messages.count_tokens",
        method="count_tokens_differential",
    )


def audit_gemini_count_tokens(
    count_tokens: Callable[..., Any],
    *,
    model: str = GEMINI_MODEL,
    glyphs: Iterable[str] | str | None = None,
    repeats: int = DELTA_REPEATS,
) -> dict[str, Any]:
    """Run the free Gemini ``models.countTokens`` differential probe.

    ``count_tokens`` is called as ``count_tokens(model=model, contents=text)``
    and may return an integer or an object/mapping carrying ``total_tokens`` /
    ``totalTokens``.
    """

    def kwargs_factory(call_model: str, text: str) -> dict[str, Any]:
        return {"model": call_model, "contents": text}

    return _audit_differential_counter(
        tokenizer_name="gemini",
        count_tokens=count_tokens,
        model=model,
        glyphs=glyphs,
        repeats=repeats,
        call_kwargs_factory=kwargs_factory,
        count_keys=_GEMINI_COUNT_KEYS,
        endpoint="models.countTokens",
        method="count_tokens_differential",
    )


def make_anthropic_counter(
    api_key: str | None = None,
) -> Callable[..., Any]:
    """Build a lazy Anthropic counter callable; never logs credentials."""

    try:
        import anthropic
    except ImportError as exc:
        raise TokenizerUnavailableError(
            "Anthropic SDK is not installed; install anthropic to run the free "
            "count_tokens probe"
        ) from exc
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise TokenizerUnavailableError(
            "Anthropic credentials are not configured in the environment"
        )
    client = anthropic.Anthropic(api_key=key)

    def count_tokens(*, model: str, messages: list[dict[str, str]]) -> Any:
        return client.messages.count_tokens(model=model, messages=messages)

    return count_tokens


def make_gemini_counter(
    api_key: str | None = None,
) -> Callable[..., Any]:
    """Build a lazy Gemini counter callable; never logs credentials."""

    try:
        from google import genai
    except ImportError as exc:
        raise TokenizerUnavailableError(
            "Google Gen AI SDK is not installed; install google-genai to run "
            "the free models.countTokens probe"
        ) from exc
    key = (
        api_key
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
    )
    if not key:
        raise TokenizerUnavailableError(
            "Gemini credentials are not configured in the environment"
        )
    client = genai.Client(api_key=key)

    def count_tokens(*, model: str, contents: str) -> Any:
        return client.models.count_tokens(model=model, contents=contents)

    return count_tokens

def _unavailable_counter(message: str) -> Callable[..., Any]:
    def count_tokens(**_kwargs: Any) -> Any:
        raise TokenizerUnavailableError(message)

    return count_tokens


def _probe_status(
    *,
    tokenizer_name: str,
    requested: bool,
    status: str,
    error: str | None = None,
    model: str | None = None,
    method: str | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "tokenizer": tokenizer_name,
        "requested": requested,
        "status": status,
        "passed": False,
        "glyph_count": 0,
        "failures": [],
        "glyphs": [],
    }
    if model is not None:
        entry["model"] = model
    if method is not None:
        entry["method"] = method
    if path is not None:
        entry["path"] = path
    if error is not None:
        entry["error"] = error
    return entry


def _probe_result_or_error(
    *,
    tokenizer_name: str,
    requested: bool,
    runner: Callable[[], dict[str, Any]],
    model: str | None = None,
    method: str | None = None,
) -> dict[str, Any]:
    try:
        result = runner()
    except TokenizerUnavailableError as exc:
        return _probe_status(
            tokenizer_name=tokenizer_name,
            requested=requested,
            status="unavailable",
            error=str(exc),
            model=model,
            method=method,
        )
    except TokenizerProbeError as exc:
        return _probe_status(
            tokenizer_name=tokenizer_name,
            requested=requested,
            status="error",
            error=str(exc),
            model=model,
            method=method,
        )
    except TokenizerAuditError as exc:
        return _probe_status(
            tokenizer_name=tokenizer_name,
            requested=requested,
            status="failed",
            error=str(exc),
            model=model,
            method=method,
        )
    result["requested"] = requested
    if "status" not in result:
        result["status"] = "passed" if result.get("passed") else "failed"
    return result


def _ordered_disqualified(
    glyph_order: list[str],
    disqualified: set[str],
) -> list[str]:
    ordered = [glyph for glyph in glyph_order if glyph in disqualified]
    known = set(glyph_order)
    ordered.extend(sorted(glyph for glyph in disqualified if glyph not in known))
    return ordered


def run_cross_tokenizer_audit(
    *,
    deepseek_tokenizer_path: str | os.PathLike[str] | None = None,
    anthropic_counter: Callable[..., Any] | None = None,
    gemini_counter: Callable[..., Any] | None = None,
    anthropic_model: str = ANTHROPIC_MODEL,
    gemini_model: str = GEMINI_MODEL,
    repeats: int = DELTA_REPEATS,
    glyphs: Iterable[str] | str | None = None,
    deepseek_tokenizer: Any | None = None,
    deepseek_auto: bool = False,
) -> dict[str, Any]:
    """Run available tokenizer probes and apply the hard pruning gate."""

    if glyphs is None:
        resolved_glyphs = PLANE0_GLYPHS
        precheck = plane0_precheck(None)
    else:
        resolved_glyphs = _resolve_glyphs(glyphs)
        precheck = plane0_precheck(resolved_glyphs)
    repeat_count = _validate_repeats(repeats)
    glyph_order = [glyph for glyph in resolved_glyphs if isinstance(glyph, str)]
    all_string_glyphs = all(isinstance(glyph, str) for glyph in resolved_glyphs)

    deepseek_requested = (
        deepseek_tokenizer is not None
        or deepseek_tokenizer_path is not None
        or deepseek_auto
    )
    anthropic_requested = anthropic_counter is not None
    gemini_requested = gemini_counter is not None

    if not precheck["passed"]:
        blocked_error = "blocked by Plane-0 precheck"
        deepseek_report = _probe_status(
            tokenizer_name="deepseek",
            requested=deepseek_requested,
            status="not_run",
            error=blocked_error,
            model=DEEPSEEK_MODEL,
            method="local_tokenizer_exact",
        )
        anthropic_report = _probe_status(
            tokenizer_name="anthropic",
            requested=anthropic_requested,
            status="not_run",
            error=blocked_error,
            model=anthropic_model,
            method="count_tokens_differential",
        )
        gemini_report = _probe_status(
            tokenizer_name="gemini",
            requested=gemini_requested,
            status="not_run",
            error=blocked_error,
            model=gemini_model,
            method="count_tokens_differential",
        )
    else:
        deepseek_path = deepseek_tokenizer_path
        deepseek_auto_error: str | None = None
        if (
            deepseek_auto
            and deepseek_tokenizer is None
            and deepseek_path is None
        ):
            try:
                deepseek_path = str(resolve_deepseek_tokenizer_path(None))
            except TokenizerUnavailableError as exc:
                deepseek_auto_error = str(exc)

        if deepseek_auto_error is not None:
            deepseek_report = _probe_status(
                tokenizer_name="deepseek",
                requested=True,
                status="unavailable",
                error=deepseek_auto_error,
                model=DEEPSEEK_MODEL,
                method="local_tokenizer_exact",
            )
        elif deepseek_tokenizer is None and deepseek_path is None:
            deepseek_report = _probe_status(
                tokenizer_name="deepseek",
                requested=False,
                status="unavailable",
                error="local DeepSeek tokenizer path was not provided",
                model=DEEPSEEK_MODEL,
                method="local_tokenizer_exact",
            )
        else:
            def run_deepseek() -> dict[str, Any]:
                return audit_deepseek_tokenizer(
                    deepseek_path,
                    glyphs=resolved_glyphs,
                    tokenizer=deepseek_tokenizer,
                )

            deepseek_report = _probe_result_or_error(
                tokenizer_name="deepseek",
                requested=True,
                runner=run_deepseek,
                model=DEEPSEEK_MODEL,
                method="local_tokenizer_exact",
            )

        if not anthropic_requested:
            anthropic_report = _probe_status(
                tokenizer_name="anthropic",
                requested=False,
                status="unavailable",
                error="no Anthropic count_tokens counter was provided",
                model=anthropic_model,
                method="count_tokens_differential",
            )
        else:
            def run_anthropic() -> dict[str, Any]:
                return audit_anthropic_count_tokens(
                    anthropic_counter,
                    model=anthropic_model,
                    glyphs=resolved_glyphs,
                    repeats=repeat_count,
                )

            anthropic_report = _probe_result_or_error(
                tokenizer_name="anthropic",
                requested=True,
                runner=run_anthropic,
                model=anthropic_model,
                method="count_tokens_differential",
            )

        if not gemini_requested:
            gemini_report = _probe_status(
                tokenizer_name="gemini",
                requested=False,
                status="unavailable",
                error="no Gemini countTokens counter was provided",
                model=gemini_model,
                method="count_tokens_differential",
            )
        else:
            def run_gemini() -> dict[str, Any]:
                return audit_gemini_count_tokens(
                    gemini_counter,
                    model=gemini_model,
                    glyphs=resolved_glyphs,
                    repeats=repeat_count,
                )

            gemini_report = _probe_result_or_error(
                tokenizer_name="gemini",
                requested=True,
                runner=run_gemini,
                model=gemini_model,
                method="count_tokens_differential",
            )

    probes = {
        "deepseek": deepseek_report,
        "anthropic": anthropic_report,
        "gemini": gemini_report,
    }
    requested_reports = [
        report for report in probes.values() if report.get("requested")
    ]
    probes_passed = bool(requested_reports) and all(
        report.get("passed") is True for report in requested_reports
    )
    passed = bool(precheck["passed"]) and probes_passed

    disqualified: set[str] = set()
    for violation in precheck["violations"]:
        glyph = violation.get("glyph")
        if isinstance(glyph, str) and len(glyph) == 1:
            disqualified.add(glyph)
    for report in probes.values():
        for entry in report.get("glyphs", []):
            if not entry.get("passed", False):
                glyph = entry.get("glyph")
                if isinstance(glyph, str):
                    disqualified.add(glyph)
    disqualified_list = _ordered_disqualified(glyph_order, disqualified)

    complete = bool(precheck["passed"]) and all(
        report.get("requested") is True and report.get("passed") is True
        for report in probes.values()
    )

    audit_report: dict[str, Any] = {
        "passed": passed,
        "complete": complete,
        "threshold": TOKENIZER_MAX_AVG_TOKENS,
        "repeats": repeat_count,
        "glyph_count": len(resolved_glyphs),
        "glyphs": list(resolved_glyphs) if all_string_glyphs else None,
        "models": {
            "deepseek": DEEPSEEK_MODEL,
            "anthropic": anthropic_model,
            "gemini": gemini_model,
        },
        "plane0_precheck": precheck,
        "disqualified_glyphs": disqualified_list,
        "disqualified_count": len(disqualified_list),
        "freeze_suggested": passed and not disqualified_list,
        "deepseek": deepseek_report,
        "anthropic": anthropic_report,
        "gemini": gemini_report,
    }
    return audit_report


def prune_glyphs(report: Mapping[str, Any]) -> dict[str, Any]:
    """Build a deterministic pruning plan without modifying any files."""

    disqualified_raw = report.get("disqualified_glyphs", [])
    disqualified = [
        glyph for glyph in disqualified_raw if isinstance(glyph, str)
    ]
    reasons: dict[str, list[dict[str, Any]]] = {
        glyph: [] for glyph in disqualified
    }

    precheck = report.get("plane0_precheck", {})
    if isinstance(precheck, Mapping):
        for violation in precheck.get("violations", []):
            if not isinstance(violation, Mapping):
                continue
            glyph = violation.get("glyph")
            if isinstance(glyph, str) and glyph in reasons:
                reasons[glyph].append(
                    {
                        "tokenizer": "plane0_precheck",
                        "reasons": [violation.get("reason", "Plane-0 violation")],
                    }
                )

    for tokenizer_name in ("deepseek", "anthropic", "gemini"):
        probe = report.get(tokenizer_name, {})
        if not isinstance(probe, Mapping):
            continue
        for entry in probe.get("glyphs", []):
            if not isinstance(entry, Mapping) or entry.get("passed", False):
                continue
            glyph = entry.get("glyph")
            if isinstance(glyph, str):
                reasons.setdefault(glyph, []).append(
                    {
                        "tokenizer": tokenizer_name,
                        "reasons": list(entry.get("reasons", [])),
                    }
                )

    glyphs_value = report.get("glyphs")
    if isinstance(glyphs_value, list):
        all_glyphs = [glyph for glyph in glyphs_value if isinstance(glyph, str)]
    else:
        all_glyphs = list(PLANE0_GLYPHS)
    disqualified_set = set(disqualified) | set(reasons)
    ordered_disqualified = _ordered_disqualified(all_glyphs, disqualified_set)
    for glyph in ordered_disqualified:
        reasons.setdefault(glyph, [])
    surviving = [glyph for glyph in all_glyphs if glyph not in disqualified_set]

    return {
        "passed": bool(report.get("passed")),
        "complete": bool(report.get("complete")),
        "disqualified_glyphs": ordered_disqualified,
        "disqualified_count": len(ordered_disqualified),
        "reasons": {glyph: reasons[glyph] for glyph in ordered_disqualified},
        "surviving_glyphs": surviving,
        "surviving_count": len(surviving),
        "freeze_suggested": bool(report.get("passed"))
        and not ordered_disqualified,
        "note": (
            "No files were modified; freeze obsidian_codex_v1.md only after "
            "the full cross-tokenizer audit passes."
        ),
    }

def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Zero-cost cross-tokenizer Plane-0 atomicity audit for Onyx v1.0."
        )
    )
    parser.add_argument(
        "--deepseek-tokenizer",
        "--tokenizer",
        dest="deepseek_tokenizer",
        metavar="PATH",
        default=None,
        help="Path to a local DeepSeek tokenizer.json.",
    )
    parser.add_argument(
        "--run-anthropic",
        "--anthropic",
        dest="run_anthropic",
        action="store_true",
        help="Run the free Anthropic messages.count_tokens differential probe.",
    )
    parser.add_argument(
        "--run-gemini",
        "--gemini",
        dest="run_gemini",
        action="store_true",
        help="Run the free Gemini models.countTokens differential probe.",
    )
    parser.add_argument(
        "--anthropic-model",
        default=os.environ.get(ANTHROPIC_MODEL_ENV) or ANTHROPIC_MODEL,
        help=f"Anthropic model id (default: {ANTHROPIC_MODEL}).",
    )
    parser.add_argument(
        "--gemini-model",
        default=os.environ.get(GEMINI_MODEL_ENV) or GEMINI_MODEL,
        help=f"Gemini model id (default: {GEMINI_MODEL}).",
    )
    parser.add_argument(
        "--repeats",
        type=_positive_int,
        default=DELTA_REPEATS,
        help=f"Differential probe repetitions (default: {DELTA_REPEATS}).",
    )
    parser.add_argument(
        "--json-out",
        dest="json_out",
        metavar="PATH",
        default=None,
        help="Write the deterministic JSON report to PATH.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    anthropic_counter: Callable[..., Any] | None = None
    if args.run_anthropic:
        try:
            anthropic_counter = make_anthropic_counter()
        except TokenizerUnavailableError as exc:
            anthropic_counter = _unavailable_counter(str(exc))

    gemini_counter: Callable[..., Any] | None = None
    if args.run_gemini:
        try:
            gemini_counter = make_gemini_counter()
        except TokenizerUnavailableError as exc:
            gemini_counter = _unavailable_counter(str(exc))

    report = run_cross_tokenizer_audit(
        deepseek_tokenizer_path=args.deepseek_tokenizer,
        anthropic_counter=anthropic_counter,
        gemini_counter=gemini_counter,
        anthropic_model=args.anthropic_model,
        gemini_model=args.gemini_model,
        repeats=args.repeats,
        deepseek_auto=True,
    )

    serialized = json.dumps(
        report, ensure_ascii=False, indent=2, sort_keys=True
    )
    if args.json_out:
        try:
            Path(args.json_out).write_text(
                serialized + "\n", encoding="utf-8"
            )
        except OSError as exc:
            print(
                f"failed to write JSON report: {type(exc).__name__}",
                file=sys.stderr,
            )
            return 1
    print(serialized)

    requested_failed = any(
        entry.get("requested") is True and entry.get("passed") is not True
        for entry in (report["deepseek"], report["anthropic"], report["gemini"])
    )
    return 0 if report["passed"] and not requested_failed else 1


if __name__ == "__main__":
    sys.exit(main())
