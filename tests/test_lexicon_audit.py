import unicodedata

import gatekeeper as gk
import lexicon_audit as la


def test_lexicon_audit_passes_with_expected_shape():
    report = la.audit()
    assert report["passed"], report["errors"]
    assert report["count"] == 60
    assert report["tier_counts"] == {"ascii": 23, "greek": 21, "math": 16}
    assert report["core_operators"] == list(gk.CORE_OPERATORS)
    assert len(la.CORE_OPERATORS) == 23
    assert tuple(report["core_operators"]) == la.CORE_OPERATORS


def test_symbol_tiers_and_codepoint_constraints():
    seen_symbols = set()
    seen_codepoints = set()
    for spec in la.SYMBOL_TABLE:
        assert len(spec.symbol) == 1
        assert spec.symbol not in seen_symbols
        seen_symbols.add(spec.symbol)
        codepoint = ord(spec.symbol)
        assert codepoint not in seen_codepoints
        seen_codepoints.add(codepoint)
        assert codepoint <= 0xFFFF
        assert not 0x10000 <= codepoint <= 0x1FFFF
        assert unicodedata.category(spec.symbol) != "Cf"
        assert len(spec.symbol.encode("utf-8")) == la.TIER_BYTE_LENGTH[spec.tier]

    assert len(la.SYMBOL_TABLE) == 60
    assert la.CORE_OPERATORS == (
        "+", "-", "*", "/", "=", "<", ">", "|", "&", "^", "~", ":",
        "!", "@", "#", "%", "?", ".", ",", ";", "(", ")", "_",
    )


def test_audit_detects_duplicate_symbol(monkeypatch):
    duplicate = la.SYMBOL_TABLE + (la.SYMBOL_TABLE[0],)
    monkeypatch.setattr(la, "SYMBOL_TABLE", duplicate)
    report = la.audit()
    assert not report["passed"]
    assert any("outside" in error for error in report["errors"])
    assert any("duplicate" in error for error in report["errors"])


def test_cli_reports_pass(capsys):
    assert la.main([]) == 0
    output = capsys.readouterr().out
    assert "PASS" in output
    assert "60 symbols" in output
