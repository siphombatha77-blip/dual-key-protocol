"""Plane-0 BMP lexicon for the dual-key compression DSL.

The first 23 symbols are the core ASCII operators indexed by the Z_23
turn permutation in gatekeeper.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class SymbolSpec:
    symbol: str
    tier: str
    name: str
    role: str


TIER_BYTE_LENGTH = {"ascii": 1, "greek": 2, "math": 3}
MAX_SYMBOLS = 60
MIN_SYMBOLS = 45

SYMBOL_TABLE: tuple[SymbolSpec, ...] = (
    # Tier 1: 1-byte ASCII core operators (exactly 23; order is the Z_23 index).
    SymbolSpec("+", "ascii", "plus", "addition/aggregation"),
    SymbolSpec("-", "ascii", "minus", "subtraction/removal"),
    SymbolSpec("*", "ascii", "times", "multiplication/combination"),
    SymbolSpec("/", "ascii", "slash", "division/alternative"),
    SymbolSpec("=", "ascii", "equals", "equality/binding"),
    SymbolSpec("<", "ascii", "less", "less-than/selection"),
    SymbolSpec(">", "ascii", "greater", "greater-than/selection"),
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
    SymbolSpec(".", "ascii", "dot", "member/part"),
    SymbolSpec(",", "ascii", "comma", "tuple/sequence"),
    SymbolSpec(";", "ascii", "semicolon", "statement/terminator"),
    SymbolSpec("(", "ascii", "lparen", "group-open"),
    SymbolSpec(")", "ascii", "rparen", "group-close"),
    SymbolSpec("_", "ascii", "underscore", "hole/placeholder"),
    # Tier 2: 2-byte Greek variables/predicates.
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
    # Tier 3: 3-byte math/arrow logic primitives.
    SymbolSpec("∀", "math", "forall", "universal quantifier"),
    SymbolSpec("∃", "math", "exists", "existential quantifier"),
    SymbolSpec("∈", "math", "in", "set membership"),
    SymbolSpec("∉", "math", "not-in", "set non-membership"),
    SymbolSpec("⊂", "math", "subset", "subset"),
    SymbolSpec("⊃", "math", "superset", "superset"),
    SymbolSpec("∧", "math", "and", "logical and"),
    SymbolSpec("∨", "math", "or", "logical or"),
    SymbolSpec("≡", "math", "equiv", "equivalent"),
    SymbolSpec("≠", "math", "neq", "not equal"),
    SymbolSpec("≤", "math", "leq", "less or equal"),
    SymbolSpec("≥", "math", "geq", "greater or equal"),
    SymbolSpec("→", "math", "rarrow", "implication/mapping"),
    SymbolSpec("←", "math", "larrow", "reverse mapping"),
    SymbolSpec("↔", "math", "biarrow", "bidirectional relation"),
    SymbolSpec("⇒", "math", "rarrow2", "entailment"),
)

CORE_OPERATORS: tuple[str, ...] = tuple(
    spec.symbol for spec in SYMBOL_TABLE if spec.tier == "ascii"
)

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


def audit() -> dict[str, object]:
    errors: list[str] = []
    seen_symbols: dict[str, int] = {}
    seen_codepoints: dict[int, int] = {}

    count = len(SYMBOL_TABLE)
    if not MIN_SYMBOLS <= count <= MAX_SYMBOLS:
        errors.append(f"symbol count {count} outside {MIN_SYMBOLS}..{MAX_SYMBOLS}")

    if len(CORE_OPERATORS) != 23:
        errors.append(f"core operator count is {len(CORE_OPERATORS)}, expected 23")

    tier_counts = {tier: 0 for tier in TIER_BYTE_LENGTH}
    for index, spec in enumerate(SYMBOL_TABLE):
        symbol = spec.symbol
        if spec.tier not in TIER_BYTE_LENGTH:
            errors.append(f"entry {index}: unknown tier {spec.tier!r}")
            continue
        tier_counts[spec.tier] += 1

        if len(symbol) != 1:
            errors.append(f"entry {index} ({spec.name}): expected one Unicode code point")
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
        if 0x10000 <= codepoint <= 0x1FFFF:
            errors.append(f"entry {index}: {symbol!r} is a Plane-1 glyph")
        if _is_zero_width(codepoint):
            errors.append(f"entry {index}: {symbol!r} is a zero-width/format character")

        expected_bytes = TIER_BYTE_LENGTH[spec.tier]
        actual_bytes = len(symbol.encode("utf-8"))
        if actual_bytes != expected_bytes:
            errors.append(
                f"entry {index} ({spec.name}): UTF-8 length {actual_bytes}, "
                f"expected {expected_bytes} for tier {spec.tier}"
            )

        if spec.tier == "ascii" and not codepoint < 0x80:
            errors.append(f"entry {index}: {symbol!r} is not 1-byte ASCII")
        elif spec.tier == "greek" and not 0x0370 <= codepoint <= 0x03FF:
            errors.append(f"entry {index}: {symbol!r} is not in the Greek block")
        elif spec.tier == "math" and not 0x2190 <= codepoint <= 0x22FF:
            errors.append(f"entry {index}: {symbol!r} is not in the arrows/math range")

    ascii_symbols = tuple(
        spec.symbol for spec in SYMBOL_TABLE if spec.tier == "ascii"
    )
    if ascii_symbols != CORE_OPERATORS:
        errors.append("ascii tier does not match CORE_OPERATORS order")

    return {
        "passed": not errors,
        "errors": errors,
        "count": count,
        "tier_counts": tier_counts,
        "core_operators": list(CORE_OPERATORS),
        "symbols": [asdict(spec) for spec in SYMBOL_TABLE],
    }


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description="Audit the Plane-0 BMP lexicon.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report")
    args = parser.parse_args(argv)

    report = audit()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Plane-0 lexicon audit: {report['count']} symbols")
        for tier, count in report["tier_counts"].items():
            print(f"  {tier}: {count} symbols, {TIER_BYTE_LENGTH[tier]} UTF-8 byte(s)")
        print()
        for spec in SYMBOL_TABLE:
            print(
                f"  {spec.symbol}  tier={spec.tier:<5} "
                f"{len(spec.symbol.encode('utf-8'))}B  U+{ord(spec.symbol):04X}  "
                f"{spec.name} ({spec.role})"
            )
        print()
        if report["passed"]:
            print("PASS")
        else:
            print("FAIL")
            for error in report["errors"]:
                print(f"  - {error}")

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
