import json
from pathlib import Path

import pytest

import gatekeeper as gk
import rotation_audit as ra
import sealing
from conftest import TEST_PASSWORD

ROOT = Path(__file__).resolve().parent.parent
SECRET = bytes.fromhex("00112233445566778899aabbccddeeff")
NONCE = "rotation-audit-nonce"
DEMO_NOW = "2026-12-27T21:30:00Z"


@pytest.fixture(scope="module")
def minted_session(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("rotation_audit_session")
    return gk.mint_session(
        out_dir,
        password=TEST_PASSWORD,
        template_a=ROOT / "attachments" / "obsidian_codex.md",
        ttl_seconds=3600,
        max_turns=10,
        now=gk.parse_timestamp(DEMO_NOW),
    )


@pytest.fixture(scope="module")
def password_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("rotation_audit_pw") / "passphrase.txt"
    path.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    return path


def test_codec_all_core_operators_match_permutation_and_inverse():
    for turn in (1, 2, 3, 7):
        forward = gk.permute_operators(SECRET, NONCE, turn)
        coverage = " ".join(gk.CORE_OPERATORS)
        expected = " ".join(forward[symbol] for symbol in gk.CORE_OPERATORS)
        rotated = gk.rotate_core_operators(coverage, SECRET, NONCE, turn)
        assert rotated == expected
        assert (
            gk.unrotate_core_operators(rotated, SECRET, NONCE, turn)
            == coverage
        )
        for symbol in gk.CORE_OPERATORS:
            assert (
                gk.rotate_core_operators(symbol, SECRET, NONCE, turn)
                == forward[symbol]
            )
            assert (
                gk.unrotate_core_operators(
                    forward[symbol], SECRET, NONCE, turn
                )
                == symbol
            )


def test_codec_non_core_characters_unchanged_and_simultaneous():
    non_core = (
        "αβγδεζηθ→←↔∀∃∈ABCxyz0123456789{}[]\"'\t\n\r \\"
    )
    for turn in (1, 2, 5):
        assert (
            gk.rotate_core_operators(non_core, SECRET, NONCE, turn)
            == non_core
        )
        assert (
            gk.unrotate_core_operators(non_core, SECRET, NONCE, turn)
            == non_core
        )

    mixed = "α:3.5; β:60; γ→ANS{210}"
    for turn in (1, 2, 5):
        forward = gk.permute_operators(SECRET, NONCE, turn)
        expected = "".join(forward.get(char, char) for char in mixed)
        rotated = gk.rotate_core_operators(mixed, SECRET, NONCE, turn)
        assert rotated == expected
        assert (
            gk.unrotate_core_operators(rotated, SECRET, NONCE, turn)
            == mixed
        )


def test_codec_decimal_quoted_and_structural_roundtrip():
    samples = [
        "α:3.5; β:60; γ→ANS{210}",
        "α:3.5; β:60; α*β→γ; γ→ANS{210}",
        "α:\"quoted\"; β:'single'; γ→ANS{210}",
        "β:_; α:3*β; α+12=2*(β+12); β→12; →ANS{12}",
    ]
    for sample in samples:
        for turn in (1, 2, 11):
            rotated = gk.rotate_core_operators(
                sample, SECRET, NONCE, turn
            )
            assert (
                gk.unrotate_core_operators(rotated, SECRET, NONCE, turn)
                == sample
            )


def test_codec_multiple_turns_distinct_and_deterministic():
    text = "α:17; β:23; α*β→δ; ε→ANS{410}"
    rotated_by_turn = [
        gk.rotate_core_operators(text, SECRET, NONCE, turn)
        for turn in (1, 2, 3, 4)
    ]
    assert len(set(rotated_by_turn)) > 1
    for turn, rotated in zip((1, 2, 3, 4), rotated_by_turn):
        assert rotated != text
        assert (
            gk.rotate_core_operators(text, SECRET, NONCE, turn) == rotated
        )
        assert (
            gk.unrotate_core_operators(rotated, SECRET, NONCE, turn)
            == text
        )


@pytest.mark.parametrize(
    "func",
    [gk.rotate_core_operators, gk.unrotate_core_operators],
)
def test_codec_validation(func):
    with pytest.raises(TypeError):
        func(123, SECRET, NONCE, 1)
    with pytest.raises(ValueError):
        func("x", b"", NONCE, 1)
    with pytest.raises(ValueError):
        func("x", SECRET, "", 1)
    with pytest.raises(ValueError):
        func("x", SECRET, NONCE, -1)
    with pytest.raises(ValueError):
        func("x", SECRET, NONCE, True)


def test_audit_passes_for_deterministic_secret_max_turn_32():
    report = ra.audit_rotation(SECRET, NONCE, max_turn=32)
    assert report["passed"] is True
    assert report["errors"] == []
    assert report["protocol_version"] == gk.PROTOCOL_VERSION
    assert report["audit_version"] == "1"
    assert report["turns_checked"] == 32
    assert report["max_turn"] == 32
    assert report["operators_checked"] == 736
    assert report["samples_checked"] == len(ra.DEFAULT_SAMPLES) * 32
    assert report["distinct_mappings"] > 1
    assert report["roundtrip_failures"] == 0
    assert report["identity_turns"] == sorted(report["identity_turns"])
    for turn in report["identity_turns"]:
        assert 1 <= turn <= 32
        forward = gk.permute_operators(SECRET, NONCE, turn)
        assert all(
            forward[symbol] == symbol for symbol in gk.CORE_OPERATORS
        )
    assert report == ra.audit_rotation(SECRET, NONCE, max_turn=32)
    dump = json.dumps(report)
    assert SECRET.hex() not in dump
    assert SECRET.hex().upper() not in dump


def test_audit_max_turn_1_and_custom_samples():
    single = ra.audit_rotation(SECRET, NONCE, max_turn=1)
    assert single["passed"] is True
    assert single["operators_checked"] == 23
    assert single["samples_checked"] == len(ra.DEFAULT_SAMPLES)

    samples = ["α:1; β:2; α+β→γ", "x=1"]
    custom = ra.audit_rotation(
        SECRET, NONCE, max_turn=2, samples=samples
    )
    assert custom["passed"] is True
    assert custom["samples_checked"] == 4


def test_audit_validation():
    for value in (0, -1, True, False, "3", 1.5, None):
        with pytest.raises((ValueError, TypeError)):
            ra.audit_rotation(SECRET, NONCE, max_turn=value)
    with pytest.raises(ValueError):
        ra.audit_rotation(b"", NONCE)
    with pytest.raises(ValueError):
        ra.audit_rotation("not-bytes", NONCE)
    with pytest.raises(ValueError):
        ra.audit_rotation(SECRET, "")
    with pytest.raises(ValueError):
        ra.audit_rotation(SECRET, 123)
    for bad_samples in ("single", b"bytes", 123, ["ok", 1]):
        with pytest.raises(TypeError):
            ra.audit_rotation(
                SECRET, NONCE, max_turn=2, samples=bad_samples
            )


def test_audit_fails_degenerate_identity_rotation(monkeypatch):
    monkeypatch.setattr(
        gk,
        "derive_turn_permutation",
        lambda secret, nonce, turn: (1, 0),
    )
    report = ra.audit_rotation(SECRET, NONCE, max_turn=2)
    assert report["passed"] is False
    assert report["identity_turns"] == [1, 2]
    assert report["distinct_mappings"] == 1
    assert report["errors"]


def test_default_paths_use_renamed_attachments():
    assert ra.DEFAULT_ATTACHMENT_A == "attachments/obsidian_codex.md"
    assert ra.DEFAULT_ATTACHMENT_B == "attachments/aegis_seal.sealed.json"


def _cli_args(minted_session, password_file, *extra):
    return [
        "--attachment-a",
        minted_session["obsidian_codex"],
        "--attachment-b",
        minted_session["aegis_seal"],
        "--password-file",
        str(password_file),
        "--now",
        DEMO_NOW,
        *extra,
    ]


def test_cli_success_with_minted_session(
    minted_session, password_file, capsys
):
    rc = ra.main(_cli_args(minted_session, password_file))
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    summary = json.loads(captured.out)
    assert summary["status"] == "OK"
    assert summary["passed"] is True
    assert summary["nonce"] == minted_session["nonce"]
    assert summary["max_turn"] == 10
    assert summary["turns_checked"] == 10
    assert summary["operators_checked"] == 230
    assert SECRET.hex() not in captured.out
    assert "share_b" not in captured.out
    assert TEST_PASSWORD not in captured.out
    assert TEST_PASSWORD not in captured.err
    token_b = gk.load_attachment_b(
        minted_session["aegis_seal"], password=TEST_PASSWORD
    )
    assert json.dumps(token_b["share_b"]) not in captured.out


def test_cli_turns_override_and_expired(
    minted_session, password_file, capsys
):
    rc = ra.main(
        _cli_args(minted_session, password_file, "--turns", "3")
    )
    captured = capsys.readouterr()
    assert rc == 0
    summary = json.loads(captured.out)
    assert summary["max_turn"] == 3
    assert summary["turns_checked"] == 3

    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--password-file",
            str(password_file),
            "--now",
            "2028-01-01T00:00:00Z",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("FAIL:")

    rc = ra.main(
        _cli_args(minted_session, password_file, "--turns", "0")
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.err.startswith("FAIL:")


def test_cli_missing_or_corrupt_attachments(
    minted_session, password_file, tmp_path, capsys
):
    rc = ra.main(
        [
            "--attachment-a",
            str(tmp_path / "missing.md"),
            "--attachment-b",
            minted_session["aegis_seal"],
            "--password-file",
            str(password_file),
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.err.startswith("FAIL:")
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out

    bad_b = tmp_path / "bad.json"
    bad_b.write_text("{not-json", encoding="utf-8")
    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            str(bad_b),
            "--password-file",
            str(password_file),
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.err.startswith("FAIL:")
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out


def test_cli_tampered_share_b_fails(
    minted_session, password_file, tmp_path, capsys
):
    token_b = gk.load_attachment_b(
        minted_session["aegis_seal"], password=TEST_PASSWORD
    )
    token_b["share_b"] = list(token_b["share_b"])
    token_b["share_b"][0] = (token_b["share_b"][0] + 1) % 257
    tampered_b = tmp_path / "tampered_aegis_seal.sealed.json"
    sealing.write_sealed_token(tampered_b, token_b, TEST_PASSWORD)

    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            str(tampered_b),
            "--password-file",
            str(password_file),
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.err.startswith("FAIL:")
    assert SECRET.hex() not in captured.out
    assert SECRET.hex() not in captured.err
    assert "share_b" not in captured.out
    assert TEST_PASSWORD not in captured.out
    assert TEST_PASSWORD not in captured.err


def test_cli_env_password_succeeds(minted_session, monkeypatch, capsys):
    monkeypatch.setenv("DUAL_KEY_PASSWORD", TEST_PASSWORD)
    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert json.loads(captured.out)["status"] == "OK"
    assert TEST_PASSWORD not in captured.out
    assert TEST_PASSWORD not in captured.err


def test_cli_missing_password_fails_cleanly(
    minted_session, monkeypatch, capsys
):
    monkeypatch.delenv("DUAL_KEY_PASSWORD", raising=False)
    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("FAIL:")
    assert "passphrase" in captured.err.lower()
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out


def test_cli_wrong_password_fails_without_leaking(
    minted_session, monkeypatch, tmp_path, capsys
):
    monkeypatch.delenv("DUAL_KEY_PASSWORD", raising=False)
    wrong_password = "Wrong_Rotation_Passphrase_123!"
    pw_file = tmp_path / "wrong_passphrase.txt"
    pw_file.write_text(wrong_password + "\n", encoding="utf-8")
    rc = ra.main(
        [
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--password-file",
            str(pw_file),
            "--now",
            DEMO_NOW,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("FAIL:")
    assert wrong_password not in captured.err
    assert wrong_password not in captured.out
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out
