"""Frozen Obsidian Codex v1.0 Plane-0 lexicon.

This module is the canonical v1.0 replacement for the legacy v0.1
``lexicon_audit.SYMBOL_TABLE`` while leaving all v0.1 modules and assets
untouched.  Every glyph was audited against the local
DeepSeek-V4.1-Flash-1214 tokenizer for exact isolated (1 token) and
contextual ``x{g}y`` (3 tokens) atomicity; all 60 pass.

Replacement map from the 16 v0.1 disqualified glyphs:

* Core (10): ``+ - * / = . , ( ) _`` -> ``± × ÷ " $ \\ ] ` « »``
  (five passing 1-byte ASCII punctuation plus five passing 2-byte BMP
  operators carried in the two-byte ``greek`` tier bucket).
* Math (6): ``∃ ∉ ⊂ ⊃ ∨ ↔`` -> ``∣ ∑ ∆ ∼ √ ↓`` (all passing 3-byte BMP
  arrows/math-range glyphs, audited against Gemini 3.8 Flash).

The Gemini 3.8 Flash live 10x delta probe subsequently disqualified seven
v1 math glyphs (``∧ ≡ ∩ ∪ ⊕ ∴ ⊥``); they are replaced by ``⋅ ≈ ∣ ∑ ∆ √ ↓``
in :data:`V1_GEMINI_REPLACEMENTS`, while the old v0.1 replacement map keeps
its 16 entries and points the affected targets at the new glyphs.

Tier labels retain the v0.1 names ``ascii``/``greek``/``math`` and their
UTF-8 byte lengths 1/2/3.  Because the five two-byte core operators are
not Greek-block characters, v1's ``greek`` tier is explicitly the
two-byte BMP tier: it contains those five core operators plus the 21
Greek variables (26 total).  Final tier counts are ascii=18, greek=26,
math=16 for 60 total, with 23 core operators in canonical rotation order.
"""

from __future__ import annotations

import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    tier: str
    name: str
    role: str


TIER_BYTE_LENGTH = {"ascii": 1, "greek": 2, "math": 3}
MAX_SYMBOLS = 60
MIN_SYMBOLS = 45

V1_SYMBOL_TABLE: tuple[SymbolSpec, ...] = (
    SymbolSpec("±", "greek", "plus-minus", "addition/subtraction/aggregation"),
    SymbolSpec("×", "greek", "times-sign", "multiplication/combination"),
    SymbolSpec("÷", "greek", "division-sign", "division/alternative"),
    SymbolSpec("<", "ascii", "less", "less-than/selection"),
    SymbolSpec(">", "ascii", "greater", "greater-than/selection"),
    SymbolSpec('"', "ascii", "dquote", "quote/string-literal"),
    SymbolSpec("$", "ascii", "dollar", "store/value-binding"),
    SymbolSpec("\\", "ascii", "backslash", "selection/abstraction"),
    SymbolSpec("]", "ascii", "rbracket", "sequence-close/tuple-end"),
    SymbolSpec("`", "ascii", "backtick", "hole/placeholder"),
    SymbolSpec("|", "ascii", "pipe", "stage/separator"),
    SymbolSpec("&", "ascii", "amp", "conjunction"),
    SymbolSpec("^", "ascii", "caret", "exclusive-or/negation"),
    SymbolSpec("~", "ascii", "tilde", "approximation/complement"),
    SymbolSpec(":", "ascii", "colon", "type/binding"),
    SymbolSpec("!", "ascii", "bang", "assertion/negation"),
    SymbolSpec("@", "ascii", "at", "application/anchor"),
    SymbolSpec("#", "ascii", "hash", "tag/identifier"),
    SymbolSpec("%", "ascii", "percent", "modulo/ratio"),
    SymbolSpec("?", "ascii", "question", "query/check"),
    SymbolSpec("«", "greek", "guillemet-open", "group-open"),
    SymbolSpec("»", "greek", "guillemet-close", "group-close"),
    SymbolSpec(";", "ascii", "semicolon", "statement/terminator"),
    SymbolSpec("α", "greek", "alpha", "variable"),
    SymbolSpec("β", "greek", "beta", "variable"),
    SymbolSpec("γ", "greek", "gamma", "variable"),
    SymbolSpec("δ", "greek", "delta", "variable/difference"),
    SymbolSpec("ε", "greek", "epsilon", "variable/small"),
    SymbolSpec("ζ", "greek", "zeta", "variable"),
    SymbolSpec("η", "greek", "eta", "variable"),
    SymbolSpec("θ", "greek", "theta", "variable/angle"),
    SymbolSpec("ι", "greek", "iota", "variable"),
    SymbolSpec("κ", "greek", "kappa", "variable/constant"),
    SymbolSpec("λ", "greek", "lambda", "variable/function"),
    SymbolSpec("μ", "greek", "mu", "variable/mean"),
    SymbolSpec("ν", "greek", "nu", "variable"),
    SymbolSpec("ξ", "greek", "xi", "variable"),
    SymbolSpec("ο", "greek", "omicron", "variable"),
    SymbolSpec("π", "greek", "pi", "predicate/constant"),
    SymbolSpec("ρ", "greek", "rho", "variable"),
    SymbolSpec("σ", "greek", "sigma", "predicate/sum"),
    SymbolSpec("τ", "greek", "tau", "variable"),
    SymbolSpec("υ", "greek", "upsilon", "variable"),
    SymbolSpec("φ", "greek", "phi", "variable"),
    SymbolSpec("∀", "math", "forall", "universal quantifier"),
    SymbolSpec("∈", "math", "in", "set membership"),
    SymbolSpec("⋅", "math", "dot-operator", "logical and/conjunction"),
    SymbolSpec("≈", "math", "approx", "equivalence/approximation"),
    SymbolSpec("≠", "math", "neq", "not equal"),
    SymbolSpec("≤", "math", "leq", "less or equal"),
    SymbolSpec("≥", "math", "geq", "greater or equal"),
    SymbolSpec("→", "math", "rarrow", "implication/mapping"),
    SymbolSpec("←", "math", "larrow", "reverse mapping"),
    SymbolSpec("⇒", "math", "rarrow2", "entailment"),
    SymbolSpec("∣", "math", "divides", "relation/restriction"),
    SymbolSpec("∑", "math", "sum", "aggregation/union"),
    SymbolSpec("∆", "math", "increment", "difference/alternative"),
    SymbolSpec("∼", "math", "similar", "similarity/equivalence relation"),
    SymbolSpec("√", "math", "radical", "derived result/conclusion"),
    SymbolSpec("↓", "math", "darrow", "decrease/contradiction/bottom"),
)

V1_CORE_OPERATORS: tuple[str, ...] = (
    "±", "×", "÷", "<", ">", '"', "$", "\\", "]", "`", "|", "&",
    "^", "~", ":", "!", "@", "#", "%", "?", "«", "»", ";",
)

V1_GLYPHS: tuple[str, ...] = tuple(spec.symbol for spec in V1_SYMBOL_TABLE)

V1_CODEX_PATH = (
    Path(__file__).resolve().parents[2] / "attachments" / "obsidian_codex_v1.md"
)

V1_OLD_TO_NEW_REPLACEMENTS: dict[str, str] = {
    "+": "±",
    "*": "×",
    "/": "÷",
    "=": "$",
    ".": "]",
    ",": "`",
    "(": "«",
    ")": "»",
    "_": '"',
    "-": "\\",
    "∃": "√",
    "∉": "∣",
    "⊂": "∑",
    "⊃": "↓",
    "∨": "∆",
    "↔": "∼",
}

V1_GEMINI_REPLACEMENTS: dict[str, str] = {
    "∧": "⋅",
    "≡": "≈",
    "∩": "∣",
    "∪": "∑",
    "⊕": "∆",
    "∴": "√",
    "⊥": "↓",
}

_ZERO_WIDTH_RANGES = (
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0xFEFF, 0xFEFF),
)


def _is_zero_width(codepoint: int) -> bool:
    if unicodedata.category(chr(codepoint)) == "Cf":
        return True
    return any(low <= codepoint <= high for low, high in _ZERO_WIDTH_RANGES)


def audit_v1_static() -> dict[str, object]:
    """Validate the frozen v1.0 symbol table without any tokenizer calls."""

    errors: list[str] = []
    seen_symbols: dict[str, int] = {}
    seen_codepoints: dict[int, int] = {}

    count = len(V1_SYMBOL_TABLE)
    if count != MAX_SYMBOLS:
        errors.append(f"symbol count {count}, expected {MAX_SYMBOLS}")
    if len(V1_CORE_OPERATORS) != 23:
        errors.append(
            f"core operator count is {len(V1_CORE_OPERATORS)}, expected 23"
        )

    table_core = tuple(spec.symbol for spec in V1_SYMBOL_TABLE[:23])
    if table_core != V1_CORE_OPERATORS:
        errors.append(
            "first 23 symbol-table entries do not match V1_CORE_OPERATORS order"
        )
    if V1_GLYPHS != tuple(spec.symbol for spec in V1_SYMBOL_TABLE):
        errors.append("V1_GLYPHS does not match V1_SYMBOL_TABLE order")

    tier_counts = {tier: 0 for tier in TIER_BYTE_LENGTH}
    for index, spec in enumerate(V1_SYMBOL_TABLE):
        symbol = spec.symbol
        if spec.tier not in TIER_BYTE_LENGTH:
            errors.append(f"entry {index}: unknown tier {spec.tier!r}")
            continue
        tier_counts[spec.tier] += 1

        if not isinstance(symbol, str) or len(symbol) != 1:
            errors.append(
                f"entry {index} ({spec.name}): expected one Unicode code point"
            )
            continue

        codepoint = ord(symbol)
        if symbol in seen_symbols:
            errors.append(
                f"entry {index}: duplicate symbol {symbol!r} "
                f"(first at entry {seen_symbols[symbol]})"
            )
        seen_symbols[symbol] = index
        if codepoint in seen_codepoints:
            errors.append(
                f"entry {index}: duplicate code point U+{codepoint:04X} "
                f"(first at entry {seen_codepoints[codepoint]})"
            )
        seen_codepoints[codepoint] = index

        if codepoint > 0xFFFF:
            errors.append(f"entry {index}: {symbol!r} is outside the BMP")
        if _is_zero_width(codepoint):
            errors.append(
                f"entry {index}: {symbol!r} is a zero-width/format character"
            )
        if codepoint < 0x20 or codepoint == 0x7F:
            errors.append(f"entry {index}: {symbol!r} is a control character")

        expected_bytes = TIER_BYTE_LENGTH[spec.tier]
        actual_bytes = len(symbol.encode("utf-8"))
        if actual_bytes != expected_bytes:
            errors.append(
                f"entry {index} ({spec.name}): UTF-8 length {actual_bytes}, "
                f"expected {expected_bytes} for tier {spec.tier}"
            )

        if spec.tier == "ascii" and not codepoint < 0x80:
            errors.append(f"entry {index}: {symbol!r} is not 1-byte ASCII")
        if spec.tier == "math" and not 0x2190 <= codepoint <= 0x22FF:
            errors.append(
                f"entry {index}: {symbol!r} is not in the arrows/math range"
            )

    return {
        "passed": not errors,
        "errors": errors,
        "count": count,
        "tier_counts": tier_counts,
        "core_operator_count": len(V1_CORE_OPERATORS),
        "core_operators": list(V1_CORE_OPERATORS),
        "glyphs": list(V1_GLYPHS),
        "symbols": [asdict(spec) for spec in V1_SYMBOL_TABLE],
    }