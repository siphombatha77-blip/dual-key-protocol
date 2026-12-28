import json
import re
import unicodedata

import lexicon_audit as legacy_la
from onyx.codex import lexicon_v1 as v1

DISQUALIFIED_V01 = set("+-*/=.,()_∃∉⊂⊃∨↔")
DISQUALIFIED_V1_GEMINI = set("∧≡∩∪⊕∴⊥")
V1_GEMINI_REPLACEMENTS = {
    "∧": "⋅",
    "≡": "≈",
    "∩": "∣",
    "∪": "∑",
    "⊕": "∆",
    "∴": "√",
    "⊥": "↓",
}
METADATA_RE = re.compile(r"<!-- dual-key-share-a\s*(\{.*?\})\s*-->", re.S)


def test_lexicon_v1_static_audit_passes_with_expected_shape():
    report = v1.audit_v1_static()
    assert report["passed"], report["errors"]
    assert report["errors"] == []
    assert report["count"] == 60
    assert report["tier_counts"] == {"ascii": 18, "greek": 26, "math": 16}
    assert report["core_operator_count"] == 23
    assert len(v1.V1_CORE_OPERATORS) == 23
    assert report["core_operators"] == list(v1.V1_CORE_OPERATORS)
    assert report["glyphs"] == list(v1.V1_GLYPHS)
    assert len(report["symbols"]) == 60


def test_v1_symbols_unique_bmp_tier_lengths_and_no_zero_width():
    assert len(v1.V1_SYMBOL_TABLE) == 60
    assert len(v1.V1_GLYPHS) == 60
    assert len(set(v1.V1_GLYPHS)) == 60
    assert len(v1.V1_CORE_OPERATORS) == 23
    assert tuple(v1.V1_CORE_OPERATORS) == v1.V1_GLYPHS[:23]

    for spec in v1.V1_SYMBOL_TABLE:
        assert spec.tier in {"ascii", "greek", "math"}
        assert isinstance(spec.name, str) and spec.name
        assert isinstance(spec.role, str) and spec.role
        assert isinstance(spec.symbol, str) and len(spec.symbol) == 1
        codepoint = ord(spec.symbol)
        assert codepoint <= 0xFFFF
        assert not 0x10000 <= codepoint <= 0x1FFFF
        assert unicodedata.category(spec.symbol) != "Cf"
        assert len(spec.symbol.encode("utf-8")) == v1.TIER_BYTE_LENGTH[spec.tier]
        if spec.tier == "ascii":
            assert codepoint < 0x80
        if spec.tier == "math":
            assert 0x2190 <= codepoint <= 0x22FF


def test_v1_preserves_42_v01_glyphs_and_replaces_23_failures():
    legacy_symbols = {spec.symbol for spec in legacy_la.SYMBOL_TABLE}
    expected_preserved = (
        legacy_symbols - DISQUALIFIED_V01 - DISQUALIFIED_V1_GEMINI
    )
    assert len(expected_preserved) == 42
    assert expected_preserved <= set(v1.V1_GLYPHS)
    removed = DISQUALIFIED_V01 | DISQUALIFIED_V1_GEMINI
    assert removed.isdisjoint(v1.V1_GLYPHS)
    assert set(v1.V1_OLD_TO_NEW_REPLACEMENTS) == DISQUALIFIED_V01
    assert set(v1.V1_OLD_TO_NEW_REPLACEMENTS.values()) <= set(v1.V1_GLYPHS)


def test_v1_gemini_replacements_present_and_old_failures_absent():
    glyphs = set(v1.V1_GLYPHS)
    assert len(v1.V1_GLYPHS) == 60
    assert len(glyphs) == 60
    assert v1.V1_GEMINI_REPLACEMENTS == V1_GEMINI_REPLACEMENTS
    assert set(v1.V1_GEMINI_REPLACEMENTS) == DISQUALIFIED_V1_GEMINI
    assert DISQUALIFIED_V1_GEMINI.isdisjoint(glyphs)
    values = list(v1.V1_GEMINI_REPLACEMENTS.values())
    assert len(set(values)) == 7
    assert set(values) <= glyphs
    for old, new in v1.V1_GEMINI_REPLACEMENTS.items():
        assert new not in DISQUALIFIED_V01
        assert len(new.encode("utf-8")) == 3
        assert 0x2190 <= ord(new) <= 0x22FF
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["∃"] == "√"
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["∉"] == "∣"
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["⊂"] == "∑"
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["⊃"] == "↓"
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["∨"] == "∆"
    assert v1.V1_OLD_TO_NEW_REPLACEMENTS["↔"] == "∼"


def test_v1_codex_file_metadata_matches_frozen_operators():
    path = v1.V1_CODEX_PATH
    assert path.name == "obsidian_codex_v1.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    match = METADATA_RE.search(text)
    assert match is not None
    metadata = json.loads(match.group(1))
    assert metadata["version"] == 1
    assert metadata["type"] == "dual-key-share-a"
    assert metadata["nonce"] == "demo-session-2026-12-27"
    assert metadata["share_a"] == [
        183, 137, 24, 133, 8, 185, 180, 52, 235, 50, 232, 249, 21, 176,
        128, 96,
    ]
    assert metadata["secret_sha256"] == (
        "a8faed6abbf35c12a4b26e40f6feb19d736d90045c83b9f9a31f638d323e6811"
    )
    assert metadata["core_operators"] == list(v1.V1_CORE_OPERATORS)
    assert len(metadata["core_operators"]) == 23
    assert "# OBSIDIAN CODEX v1.0 — Frozen Plane-0 Lexicon" in text
    assert "DeepSeek-V4.1-Flash-1214" in text
    assert "60/60" in text
    assert "Anthropic" in text and "Gemini" in text
    assert "Gemini 3.8 Flash" in text
    assert "60/60" in text
    assert "pending provider key" in text
    for failed in DISQUALIFIED_V1_GEMINI:
        assert failed not in text
    assert "→ANS{<value>}" in text
    assert "→ANS{`}" in text