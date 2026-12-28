import dataclasses
import hashlib
import json
import math
import re
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import gatekeeper as gk
import sealing
from conftest import TEST_PASSWORD

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc


def build_pair(secret: bytes = b"demo-secret-bytes-01", nonce: str = "n1"):
    shares = gk.split_secret(secret, seed=b"test-seed")
    metadata_a = {
        "version": 1,
        "type": gk.ATTACHMENT_A_TYPE,
        "nonce": nonce,
        "share_a": list(shares.share_a),
        "secret_sha256": hashlib.sha256(secret).hexdigest(),
        "core_operators": list(gk.CORE_OPERATORS),
    }
    token_b = {
        "version": 1,
        "type": gk.ATTACHMENT_B_TYPE,
        "nonce": nonce,
        "share_b": list(shares.share_b),
        "issued_at": "2026-12-27T00:00:00Z",
        "ttl_seconds": 3600,
        "max_turns": 3,
        "allowed_scopes": ["final_answer_only"],
        "redaction_mask": [],
        "anti_leak_ceiling": 0.05,
        "rendering_schema": {
            "language": "en",
            "final_marker": "FINAL:",
            "instructions": "End with FINAL: <answer>",
        },
    }
    return metadata_a, token_b, secret


def test_doc_vector_split_and_reconstruct():
    shares = gk.split_secret(bytes([173]), slopes=[94])
    assert shares.share_a == (10,)
    assert shares.share_b == (104,)
    assert gk.reconstruct_secret(shares.share_a, shares.share_b) == bytes([173])
    assert (2 * 10 - 104) % 257 == 173


@pytest.mark.parametrize("value", [0, 1, 127, 254, 255])
@pytest.mark.parametrize("slope", [0, 1, 255, 256])
def test_single_byte_roundtrip(value, slope):
    shares = gk.split_secret(bytes([value]), slopes=[slope])
    assert gk.reconstruct_secret(shares.share_a, shares.share_b) == bytes([value])


def test_multibyte_roundtrip_and_per_byte_slopes():
    secret = bytes(range(16))
    first = gk.split_secret(secret, seed=b"seed-one")
    second = gk.split_secret(secret, seed=b"seed-two")
    assert gk.reconstruct_secret(first.share_a, first.share_b) == secret
    assert gk.reconstruct_secret(second.share_a, second.share_b) == secret
    assert first.share_a != second.share_a
    slopes = [(b - a) % 257 for a, b in zip(first.share_a, first.share_b)]
    assert len(set(slopes)) > 1


def test_split_secret_validation():
    with pytest.raises(ValueError):
        gk.split_secret(b"")
    with pytest.raises(ValueError):
        gk.split_secret(b"ab", slopes=[1])
    with pytest.raises(ValueError):
        gk.split_secret(b"a", slopes=[257])
    with pytest.raises(ValueError):
        gk.split_secret(b"a", slopes=[-1])
    with pytest.raises(ValueError):
        gk.split_secret(b"a", slopes=[True])
    with pytest.raises(ValueError):
        gk.split_secret(b"a", seed=b"")


def test_reconstruct_secret_validation():
    with pytest.raises(gk.ShareMismatchError):
        gk.reconstruct_secret([], [])
    with pytest.raises(gk.ShareMismatchError):
        gk.reconstruct_secret([1], [1, 2])
    with pytest.raises(gk.ShareMismatchError):
        gk.reconstruct_secret([257], [1])
    with pytest.raises(gk.ShareMismatchError):
        gk.reconstruct_secret([0], [1])  # (0 - 1) mod 257 == 256
    with pytest.raises(gk.ShareMismatchError):
        gk.reconstruct_secret([True], [1])


def test_permutation_bijection_and_inverse():
    secret = b"permutation-secret"
    for turn in range(25):
        a, b = gk.derive_turn_permutation(secret, "session-a", turn)
        assert 1 <= a < 23
        assert math.gcd(a, 23) == 1
        assert 0 <= b < 23
        forward = gk.permute_operators(secret, "session-a", turn)
        backward = gk.unpermute_operators(secret, "session-a", turn)
        assert set(forward) == set(gk.CORE_OPERATORS)
        assert set(forward.values()) == set(gk.CORE_OPERATORS)
        for index, symbol in enumerate(gk.CORE_OPERATORS):
            mapped = gk.permute_index(index, a, b)
            assert gk.invert_index(mapped, a, b) == index
            rotated = gk.CORE_OPERATORS[mapped]
            assert forward[symbol] == rotated
            assert backward[rotated] == symbol


def test_permutation_determinism_and_turn_changes():
    secret = b"deterministic-key"
    assert gk.derive_turn_permutation(secret, "n1", 4) == gk.derive_turn_permutation(
        secret, "n1", 4
    )
    perms = [
        gk.derive_turn_permutation(secret, "n1", turn) for turn in range(12)
    ]
    assert len(set(perms)) > 1
    assert gk.derive_turn_permutation(secret, "n1", 0) != gk.derive_turn_permutation(
        secret, "n2", 0
    )
    assert gk.derive_turn_permutation(secret, "n1", 0) != gk.derive_turn_permutation(
        b"another-key", "n1", 0
    )


def test_permutation_validation():
    with pytest.raises(ValueError):
        gk.derive_turn_permutation(b"", "n", 0)
    with pytest.raises(ValueError):
        gk.derive_turn_permutation(b"k", "", 0)
    with pytest.raises(ValueError):
        gk.derive_turn_permutation(b"k", "n", -1)
    with pytest.raises(ValueError):
        gk.permute_index(23, 1, 0)
    with pytest.raises(ValueError):
        gk.permute_index(-1, 1, 0)
    with pytest.raises(ValueError):
        gk.permute_index(0, 0, 0)
    with pytest.raises(ValueError):
        gk.permute_index(0, 1, 23)


def test_minted_sealed_attachments_authorize(tmp_path):
    summary = gk.mint_session(
        tmp_path,
        password=TEST_PASSWORD,
        ttl_seconds=31536000,
        max_turns=10,
        now=datetime(2026, 12, 27, 0, 0, tzinfo=UTC),
    )
    attachment_a = gk.load_attachment_a(summary["obsidian_codex"])
    attachment_b = gk.load_attachment_b(
        summary["aegis_seal"], password=TEST_PASSWORD
    )
    grant = gk.authorize_english(
        attachment_a,
        attachment_b,
        now=datetime(2026, 12, 27, 12, 0, tzinfo=UTC),
        turn=1,
    )
    assert len(grant.secret) == 32
    assert hashlib.sha256(grant.secret).hexdigest() == summary["secret_sha256"]
    assert grant.nonce == summary["nonce"]
    assert grant.scope == "final_answer_only"
    assert grant.expires_at == datetime(2027, 12, 27, 0, 0, tzinfo=UTC)
    assert grant.turns_remaining == 9
    assert grant.secret.hex() not in repr(grant)


def test_authorize_rejects_expired_and_not_yet_valid():
    metadata_a, token_b, _ = build_pair()
    issued = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)
    with pytest.raises(gk.TokenNotYetValidError):
        gk.authorize_english(
            metadata_a, token_b, now=issued - timedelta(seconds=1), turn=1
        )
    with pytest.raises(gk.TokenExpiredError):
        gk.authorize_english(
            metadata_a, token_b, now=issued + timedelta(seconds=3600), turn=1
        )


def test_authorize_rejects_nonce_turn_and_scope_errors():
    metadata_a, token_b, _ = build_pair()
    now = datetime(2026, 12, 27, 0, 30, tzinfo=UTC)

    wrong_nonce = dict(token_b, nonce="other")
    with pytest.raises(gk.NonceMismatchError):
        gk.authorize_english(metadata_a, wrong_nonce, now=now, turn=1)

    for turn in (0, 4, True):
        with pytest.raises(gk.TurnLimitError):
            gk.authorize_english(metadata_a, token_b, now=now, turn=turn)

    with pytest.raises(gk.ScopeDeniedError):
        gk.authorize_english(
            metadata_a, token_b, now=now, turn=1, requested_scope="full"
        )


def test_authorize_rejects_tampered_share_via_commitment():
    metadata_a, token_b, _ = build_pair()
    tampered = dict(token_b, share_b=list(token_b["share_b"]))
    tampered["share_b"][0] = (tampered["share_b"][0] + 1) % 257
    now = datetime(2026, 12, 27, 0, 30, tzinfo=UTC)
    with pytest.raises(gk.ShareMismatchError):
        gk.authorize_english(metadata_a, tampered, now=now, turn=1)


def test_authorize_rejects_wrong_share_length():
    metadata_a, token_b, _ = build_pair()
    shorter = dict(token_b, share_b=list(token_b["share_b"])[:-1])
    now = datetime(2026, 12, 27, 0, 30, tzinfo=UTC)
    with pytest.raises(gk.ShareMismatchError):
        gk.authorize_english(metadata_a, shorter, now=now, turn=1)


def test_attachment_parsing_and_schema_errors(tmp_path):
    with pytest.raises(gk.AttachmentFormatError):
        gk.parse_attachment_a("# no metadata here")
    with pytest.raises(gk.AttachmentFormatError):
        gk.parse_attachment_a("<!-- dual-key-share-a {not-json} -->")

    metadata_a, token_b, _ = build_pair()
    metadata_a["secret_sha256"] = "xyz"
    with pytest.raises(gk.AttachmentFormatError):
        gk.authorize_english(
            metadata_a,
            token_b,
            now=datetime(2026, 12, 27, 0, 30, tzinfo=UTC),
            turn=1,
        )

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not-json", encoding="utf-8")
    with pytest.raises(gk.AttachmentFormatError):
        gk.load_attachment_b(bad_json)

    for mutated in (
        dict(token_b, ttl_seconds=0),
        dict(token_b, max_turns=0),
        dict(token_b, allowed_scopes=[]),
        dict(token_b, redaction_mask="secret"),
        dict(token_b, anti_leak_ceiling=2),
        dict(token_b, rendering_schema={"language": "en"}),
        dict(token_b, issued_at="not-a-timestamp"),
    ):
        with pytest.raises(gk.AttachmentFormatError):
            gk.authorize_english(
                build_pair()[0],
                mutated,
                now=datetime(2026, 12, 27, 0, 30, tzinfo=UTC),
                turn=1,
            )


def test_parse_timestamp_requires_timezone():
    with pytest.raises(gk.AttachmentFormatError):
        gk.parse_timestamp("2026-12-27T00:00:00")
    with pytest.raises(gk.AttachmentFormatError):
        gk.parse_timestamp("")
    assert gk.parse_timestamp("2026-12-27T00:00:00Z") == datetime(
        2026, 12, 27, 0, 0, tzinfo=UTC
    )


def test_redaction_is_literal_and_longest_first():
    assert (
        gk.apply_redaction("Contact Alice or ALICE today", ["Alice", "alice"])
        == "Contact [REDACTED] or [REDACTED] today"
    )
    assert (
        gk.apply_redaction("abc ab", ["ab", "abc"])
        == "[REDACTED] [REDACTED]"
    )
    assert gk.apply_redaction("a.b", ["a.b"]) == "[REDACTED]"
    assert gk.apply_redaction("unchanged", []) == "unchanged"
    assert gk.apply_redaction("unchanged", ["", None]) == "unchanged"


def test_anti_leak_blocks_english_and_allows_symbolic():
    english = gk.check_anti_leak("The answer is forty two.")
    assert english.leaked
    assert english.ratio == 1.0

    symbolic = "α:240; β*9→γ; →ANS{185}"
    report = gk.check_anti_leak(symbolic)
    assert not report.leaked
    assert report.ratio == 0.0


def test_anti_leak_boundary_is_strict():
    words = {"alpha", "beta"}
    runs = ["alpha"] + [f"{chr(98 + i)}{chr(98 + i)}" for i in range(19)]
    at_ceiling = gk.check_anti_leak(" ".join(runs), 0.05, words=words)
    assert at_ceiling.hits == 1
    assert at_ceiling.total == 20
    assert at_ceiling.ratio == 0.05
    assert not at_ceiling.leaked

    above = gk.check_anti_leak(
        " ".join(["alpha", "beta"] + runs[2:]), 0.05, words=words
    )
    assert above.hits == 2
    assert above.total == 20
    assert above.ratio == 0.1
    assert above.leaked


def test_anti_leak_case_empty_non_ascii_and_errors():
    report = gk.check_anti_leak("ALPHA", words={"alpha"})
    assert report.leaked
    assert report.ratio == 1.0

    empty = gk.check_anti_leak("")
    assert empty.total == 0
    assert empty.ratio == 0.0
    assert not empty.leaked

    non_ascii = gk.check_anti_leak("αβγ → → ∀x")
    assert non_ascii.total == 0  # "x" is length 1 and excluded
    assert non_ascii.ratio == 0.0

    with pytest.raises(gk.LeakDetectedError) as excinfo:
        gk.enforce_anti_leak("The final answer is twelve.")
    assert excinfo.value.report.leaked

    with pytest.raises(ValueError):
        gk.check_anti_leak("x", -0.1)
    with pytest.raises(ValueError):
        gk.check_anti_leak("x", 1.1)
    with pytest.raises(TypeError):
        gk.check_anti_leak("x", True)
    with pytest.raises(TypeError):
        gk.check_anti_leak(123)
def _template_a_text():
    return (ROOT / "attachments" / "obsidian_codex.md").read_text(
        encoding="utf-8"
    )


def test_grammar_fingerprint_ignores_metadata_and_detects_body_changes():
    text = _template_a_text()
    fp = gk.grammar_fingerprint(text)
    assert len(fp) == 64
    int(fp, 16)
    assert gk.grammar_fingerprint(text) == fp

    changed_metadata = text.replace("demo-session-2026-12-27", "another-nonce")
    changed_metadata = re.sub(
        r'"share_a": \[[^\]]*\]',
        '"share_a": [1, 2, 3, 4]',
        changed_metadata,
    )
    assert changed_metadata != text
    assert gk.grammar_fingerprint(changed_metadata) == fp
    assert gk.attachment_sha256(changed_metadata) != gk.attachment_sha256(text)

    changed_body = text.replace(
        "# OBSIDIAN CODEX \u2014 Symbolic Compression Core "
        "(Attachment A / Share A)",
        "# OBSIDIAN CODEX \u2014 Changed Core (Attachment A / Share A)",
    )
    assert changed_body != text
    assert gk.grammar_fingerprint(changed_body) != fp

    crlf = text.replace("\n", "\r\n")
    assert gk.grammar_fingerprint("  \n" + crlf + "\n  ") == fp
    assert gk.attachment_sha256(crlf) != gk.attachment_sha256(text)


def test_fingerprint_helpers_validate_input():
    with pytest.raises(TypeError):
        gk.grammar_fingerprint(b"bytes")
    with pytest.raises(TypeError):
        gk.attachment_sha256(None)


def _sample_grammar_hash():
    return gk.grammar_fingerprint(_template_a_text())


def test_state_header_exact_format_and_round_trip():
    grammar_hash = _sample_grammar_hash()
    nonce = "session-nonce-01"
    header = gk.format_state_header(
        nonce, 3, grammar_hash, scope="final_answer_only", max_turns=20
    )
    nonce8 = hashlib.sha256(nonce.encode("utf-8")).hexdigest()[:8]
    grammar8 = grammar_hash[:8]
    payload = f"#DK1|{nonce8}|t=3/20|g={grammar8}|s=final_answer_only"
    crc = f"{zlib.crc32(payload.encode('utf-8')) & 0xFFFFFFFF:08x}"
    assert header == f"{payload}|c={crc}"
    parsed = gk.verify_state_header(header, nonce, 3, grammar_hash)
    assert parsed == {
        "nonce8": nonce8,
        "turn": 3,
        "max_turns": 20,
        "grammar8": grammar8,
        "scope": "final_answer_only",
        "crc32": crc,
    }

    minimal = gk.format_state_header(nonce, 0, grammar_hash)
    minimal_payload = f"#DK1|{nonce8}|t=0|g={grammar8}"
    minimal_crc = f"{zlib.crc32(minimal_payload.encode('utf-8')) & 0xFFFFFFFF:08x}"
    assert minimal == f"{minimal_payload}|c={minimal_crc}"
    assert gk.verify_state_header(minimal, nonce, 0, grammar_hash) == {
        "nonce8": nonce8,
        "turn": 0,
        "max_turns": None,
        "grammar8": grammar8,
        "scope": None,
        "crc32": minimal_crc,
    }

    with_scope = gk.format_state_header(
        nonce, 1, grammar_hash, scope="final_answer_only"
    )
    parsed_scope = gk.verify_state_header(with_scope, nonce, 1, grammar_hash)
    assert parsed_scope["scope"] == "final_answer_only"
    assert parsed_scope["max_turns"] is None


def test_state_header_rejects_checksum_tamper_and_wrong_expectations():
    grammar_hash = _sample_grammar_hash()
    header = gk.format_state_header(
        "n", 2, grammar_hash, scope="final_answer_only", max_turns=5
    )
    last = header[-1]
    tampered = header[:-1] + ("0" if last != "0" else "1")
    with pytest.raises(gk.StateHeaderError):
        gk.verify_state_header(tampered, "n", 2, grammar_hash)

    with pytest.raises(gk.StateHeaderError):
        gk.verify_state_header(header, "other", 2, grammar_hash)
    with pytest.raises(gk.StateHeaderError):
        gk.verify_state_header(header, "n", 3, grammar_hash)
    with pytest.raises(gk.StateHeaderError):
        gk.verify_state_header(header, "n", 2, "0" * 64)


def test_state_header_rejects_malformed_and_validates_inputs():
    grammar_hash = _sample_grammar_hash()
    header = gk.format_state_header("n", 1, grammar_hash)
    payload, crc = header.rsplit("|c=", 1)
    malformed_headers = [
        "",
        "not-a-header",
        header + "\n",
        header + "|extra=1",
        payload.replace("#DK1", "#DK2", 1) + "|c=" + crc,
        payload + "|c=XYZ",
        payload.replace("t=1", "t=-1", 1) + "|c=" + crc,
        payload.replace("t=1", "t=01", 1) + "|c=" + crc,
        gk.format_state_header("n", 1, grammar_hash, max_turns=4).replace(
            "/4", "/0"
        ),
        payload.replace("g=", "x=", 1) + "|c=" + crc,
        header.rsplit("|", 1)[0],
    ]
    for candidate in malformed_headers:
        with pytest.raises(gk.StateHeaderError):
            gk.verify_state_header(candidate, "n", 1, grammar_hash)

    bad_calls = (
        lambda: gk.format_state_header("", 1, grammar_hash),
        lambda: gk.format_state_header("n", True, grammar_hash),
        lambda: gk.format_state_header("n", -1, grammar_hash),
        lambda: gk.format_state_header("n", "1", grammar_hash),
        lambda: gk.format_state_header("n", 1, "xyz"),
        lambda: gk.format_state_header("n", 1, "abcd"),
        lambda: gk.format_state_header("n", 1, "g" * 64),
        lambda: gk.format_state_header("n", 1, grammar_hash, max_turns=0),
        lambda: gk.format_state_header("n", 1, grammar_hash, max_turns=True),
        lambda: gk.format_state_header("n", 1, grammar_hash, max_turns=-1),
        lambda: gk.format_state_header("n", 1, grammar_hash, scope=""),
        lambda: gk.format_state_header("n", 1, grammar_hash, scope="a|b"),
        lambda: gk.format_state_header("n", 1, grammar_hash, scope="two words"),
        lambda: gk.format_state_header("n", 1, grammar_hash, scope="\u03c3"),
        lambda: gk.verify_state_header(header, "n", True, grammar_hash),
        lambda: gk.verify_state_header(header, "", 1, grammar_hash),
        lambda: gk.verify_state_header(header, "n", 1, "short"),
        lambda: gk.verify_state_header(123, "n", 1, grammar_hash),
    )
    for bad_call in bad_calls:
        with pytest.raises(gk.StateHeaderError):
            bad_call()


def test_mint_session_writes_valid_authorizing_pair(tmp_path):
    issued = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    summary = gk.mint_session(
        tmp_path,
        password=TEST_PASSWORD,
        ttl_seconds=120,
        max_turns=7,
        now=issued,
    )
    path_a = tmp_path / "obsidian_codex.md"
    path_b = tmp_path / "aegis_seal.sealed.json"
    assert path_a.is_file() and path_b.is_file()
    assert Path(summary["obsidian_codex"]) == path_a
    assert Path(summary["aegis_seal"]) == path_b
    assert summary["sealed"] is True

    attachment_a = gk.load_attachment_a(path_a)
    token_b = gk.load_attachment_b(path_b, password=TEST_PASSWORD)
    assert attachment_a.metadata["nonce"] == token_b["nonce"] == summary["nonce"]
    assert attachment_a.metadata["core_operators"] == list(gk.CORE_OPERATORS)
    assert token_b["ttl_seconds"] == 120
    assert token_b["max_turns"] == 7
    assert token_b["allowed_scopes"] == ["final_answer_only"]
    assert token_b["redaction_mask"] == []
    assert token_b["anti_leak_ceiling"] == 0.05
    assert gk.parse_timestamp(token_b["issued_at"]) == issued
    assert token_b["rendering_schema"] == gk.DEFAULT_RENDERING_SCHEMA
    assert summary["issued_at"] == "2026-12-27T12:00:00Z"
    assert summary["expires_at"] == "2026-12-27T12:02:00Z"
    assert summary["ttl_seconds"] == 120
    assert summary["max_turns"] == 7
    assert summary["scope"] == "final_answer_only"
    assert summary["share_lengths"] == {"a": 32, "b": 32}
    assert summary["protocol_version"] == gk.PROTOCOL_VERSION

    before = issued + timedelta(seconds=1)
    grant = gk.authorize_english(attachment_a, token_b, now=before, turn=1)
    assert len(grant.secret) == 32
    assert hashlib.sha256(grant.secret).hexdigest() == summary["secret_sha256"]
    assert attachment_a.metadata["secret_sha256"] == summary["secret_sha256"]

    with pytest.raises(gk.TurnLimitError):
        gk.authorize_english(attachment_a, token_b, now=before, turn=8)
    with pytest.raises(gk.TokenExpiredError):
        gk.authorize_english(
            attachment_a,
            token_b,
            now=issued + timedelta(seconds=120),
            turn=1,
        )

    template_a_text = _template_a_text()
    minted_text = path_a.read_text(encoding="utf-8")
    assert gk.grammar_fingerprint(minted_text) == gk.grammar_fingerprint(
        template_a_text
    )
    assert gk.attachment_sha256(minted_text) != gk.attachment_sha256(
        template_a_text
    )


def test_mint_session_uniqueness_and_no_secret_leakage(tmp_path):
    issued = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    first_dir = tmp_path / "one"
    second_dir = tmp_path / "two"
    first = gk.mint_session(
        first_dir, password=TEST_PASSWORD, ttl_seconds=60, now=issued
    )
    second = gk.mint_session(
        second_dir, password=TEST_PASSWORD, ttl_seconds=60, now=issued
    )
    assert first["nonce"] != second["nonce"]
    assert first["secret_sha256"] != second["secret_sha256"]

    attachment_a = gk.load_attachment_a(first_dir / "obsidian_codex.md")
    token_b = gk.load_attachment_b(
        first_dir / "aegis_seal.sealed.json", password=TEST_PASSWORD
    )
    grant = gk.authorize_english(
        attachment_a, token_b, now=issued + timedelta(seconds=1), turn=1
    )
    secret = grant.secret
    secret_hex = secret.hex()

    summary_text = json.dumps(first)
    assert "share_b" not in summary_text
    assert TEST_PASSWORD not in summary_text
    assert secret_hex not in summary_text
    assert secret not in summary_text.encode("utf-8")
    for path in (
        first_dir / "obsidian_codex.md",
        first_dir / "aegis_seal.sealed.json",
    ):
        raw = path.read_bytes()
        assert secret not in raw
        assert secret_hex.encode("ascii") not in raw
        assert secret_hex not in raw.decode("utf-8")
        assert TEST_PASSWORD not in raw.decode("utf-8")


def test_mint_session_validates_arguments(tmp_path):
    for kwargs in (
        {"ttl_seconds": 0},
        {"ttl_seconds": -1},
        {"ttl_seconds": True},
        {"max_turns": 0},
        {"max_turns": True},
        {"now": datetime(2026, 12, 27, 12, 0)},
    ):
        with pytest.raises(ValueError):
            gk.mint_session(tmp_path / "bad", **kwargs)
    assert not (tmp_path / "bad").exists()


def test_cli_mint_session_smoke(tmp_path, capsys):
    out_dir = tmp_path / "cli"
    pw_file = tmp_path / "pw.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    rc = gk.main(
        [
            "mint-session",
            "--out-dir",
            str(out_dir),
            "--password-file",
            str(pw_file),
            "--ttl-seconds",
            "300",
            "--max-turns",
            "5",
            "--now",
            "2026-12-27T12:00:00Z",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert "share_b" not in captured.out
    assert TEST_PASSWORD not in captured.out
    summary = json.loads(captured.out)
    assert summary["sealed"] is True
    assert summary["ttl_seconds"] == 300
    assert summary["max_turns"] == 5
    assert Path(summary["obsidian_codex"]) == out_dir / "obsidian_codex.md"
    assert Path(summary["aegis_seal"]) == out_dir / "aegis_seal.sealed.json"
    assert not (out_dir / "attachment_b.json").exists()
    assert summary["nonce"] == gk.load_attachment_b(
        out_dir / "aegis_seal.sealed.json", password=TEST_PASSWORD
    )["nonce"]

    attachment_a = gk.load_attachment_a(out_dir / "obsidian_codex.md")
    token_b = gk.load_attachment_b(
        out_dir / "aegis_seal.sealed.json", password=TEST_PASSWORD
    )
    grant = gk.authorize_english(
        attachment_a,
        token_b,
        now=gk.parse_timestamp("2026-12-27T12:00:01Z"),
        turn=1,
    )
    assert grant.secret.hex() not in captured.out
    assert grant.secret.hex().encode("ascii") not in captured.out.encode("utf-8")
    assert json.dumps(token_b["share_b"]) not in captured.out
    assert summary["secret_sha256"] == hashlib.sha256(grant.secret).hexdigest()


def test_anti_leak_blocks_unknown_ascii_even_with_low_ratio():
    word = "quixotic"
    assert word not in gk.COMMON_ENGLISH_WORDS
    report = gk.check_anti_leak(f"\u03b1:1; {word}; \u03b2:2", ceiling=1.0)
    assert report.hits == 0
    assert report.total == 1
    assert report.ratio == 0.0
    assert report.unknown_hits == 1
    assert report.suspicious == (word,)
    assert report.leaked
    assert report.ceiling == 1.0

    repeated = gk.check_anti_leak(
        "zulu alpha zulu bravo", 1.0, words={"alpha", "bravo"}
    )
    assert repeated.hits == 2
    assert repeated.total == 4
    assert repeated.ratio == 0.5
    assert repeated.unknown_hits == 2
    assert repeated.suspicious == ("zulu",)
    assert repeated.leaked

    with pytest.raises(gk.LeakDetectedError) as excinfo:
        gk.enforce_anti_leak(f"{word}", ceiling=1.0)
    assert excinfo.value.report.unknown_hits == 1
    assert "unknown" in str(excinfo.value).lower()


def test_anti_leak_allows_reserved_ans_and_custom_words():
    symbolic = "\u03b1:240; \u03b2*9\u2192\u03b3; \u2192ANS{185}"
    report = gk.check_anti_leak(symbolic)
    assert report.leaked is False
    assert report.unknown_hits == 0
    assert report.suspicious == ()
    assert report.total == 1
    assert report.ratio == 0.0

    assert not gk.check_anti_leak("ans", ceiling=0.0, words=set()).leaked
    custom = gk.check_anti_leak(
        "alpha beta", ceiling=1.0, words={"alpha", "beta"}
    )
    assert not custom.leaked
    assert custom.unknown_hits == 0
    custom_unknown = gk.check_anti_leak(
        "alpha omega", ceiling=1.0, words={"alpha"}
    )
    assert custom_unknown.leaked
    assert custom_unknown.unknown_hits == 1
    assert custom_unknown.suspicious == ("omega",)


def _make_grant(now=None, **token_overrides):
    metadata_a, token_b, _ = build_pair()
    token_b = dict(token_b, **token_overrides)
    return gk.authorize_english(
        metadata_a,
        token_b,
        now=now or datetime(2026, 12, 27, 0, 30, tzinfo=UTC),
        turn=1,
    )


def test_render_guard_extracts_clean_final_answer_and_redacts():
    grant = _make_grant()
    result = gk.guard_unlocked_render(
        "\u03b1:240; \u03b2:15; \u03b2*9\u2192\u03b3; FINAL:  185  ",
        grant,
    )
    assert isinstance(result, gk.RenderGuardResult)
    assert result.rendered_text == "185"
    assert result.violations == ()
    assert not result.blocked
    assert not result.redacted
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.rendered_text = "x"

    case_result = gk.guard_unlocked_render("\u03b1:1 final: 42", grant)
    assert case_result.rendered_text == "42"
    assert not case_result.blocked

    redacting_grant = _make_grant(redaction_mask=["Bob", "secretword"])
    redacted = gk.guard_unlocked_render(
        "\u03b1:1; FINAL: Ask Bob about secretword", redacting_grant
    )
    assert redacted.rendered_text == "Ask [REDACTED] about [REDACTED]"
    assert redacted.redacted
    assert not redacted.blocked
    assert grant.secret.hex() not in repr(redacted)

    multiline = gk.guard_unlocked_render(
        "\u03b1:1 FINAL: 42\nTRAILING LINE", grant
    )
    assert multiline.rendered_text == "42"
    assert not multiline.blocked


def test_render_guard_blocks_missing_marker_and_empty_answer():
    grant = _make_grant()
    missing = gk.guard_unlocked_render("\u03b1:1; \u03b2:2", grant)
    assert missing.blocked
    assert missing.rendered_text == ""
    assert missing.violations == ("missing_final_marker",)
    assert not missing.redacted

    empty = gk.guard_unlocked_render("\u03b1:1; FINAL:   \nnext", grant)
    assert empty.blocked
    assert empty.rendered_text == ""
    assert empty.violations == ("empty_final_answer",)


def test_render_guard_blocks_english_and_unknown_prefix():
    grant = _make_grant()
    english = gk.guard_unlocked_render(
        "The final answer is forty two FINAL: 42", grant
    )
    assert english.blocked
    assert english.rendered_text == ""
    assert "prefix_leak_ratio" in english.violations
    assert "prefix_unknown_ascii" not in english.violations

    unknown = gk.guard_unlocked_render(
        "\u03b1:1; quixotic; FINAL: 42", grant
    )
    assert unknown.blocked
    assert unknown.rendered_text == ""
    assert unknown.violations == ("prefix_unknown_ascii",)

    both = gk.guard_unlocked_render("The quixotic FINAL: 42", grant)
    assert both.blocked
    assert both.violations == ("prefix_leak_ratio", "prefix_unknown_ascii")


def test_render_guard_unsupported_scope_marker_and_validation():
    grant = _make_grant()
    full_grant = dataclasses.replace(grant, scope="full")
    result = gk.guard_unlocked_render("\u03b1:1; FINAL: 42", full_grant)
    assert result.blocked
    assert result.rendered_text == ""
    assert result.violations == ("unsupported_scope",)

    custom = gk.guard_unlocked_render(
        "\u03b1:1=>\u03b2:2\n\u03b3:3=> 185", grant, marker="=>"
    )
    assert custom.rendered_text == "185"
    assert not custom.blocked

    default_marker = dataclasses.replace(
        grant,
        rendering_schema={"language": "en", "instructions": "final"},
    )
    fallback = gk.guard_unlocked_render("\u03b1:1 FINAL: 9", default_marker)
    assert fallback.rendered_text == "9"
    assert not fallback.blocked

    with pytest.raises(gk.RenderPolicyError):
        gk.guard_unlocked_render("FINAL: 1", object())
    with pytest.raises(gk.RenderPolicyError):
        gk.guard_unlocked_render("FINAL: 1", grant, marker="")
    with pytest.raises(gk.RenderPolicyError):
        gk.guard_unlocked_render("FINAL: 1", grant, marker="   ")
    with pytest.raises(gk.RenderPolicyError):
        gk.guard_unlocked_render(
            "FINAL: 1", dataclasses.replace(grant, rendering_schema=[])
        )
    with pytest.raises(gk.RenderPolicyError):
        gk.guard_unlocked_render(
            "FINAL: 1",
            dataclasses.replace(grant, rendering_schema={"final_marker": ""}),
        )
    with pytest.raises(TypeError):
        gk.guard_unlocked_render(123, grant)


def build_ledger_pair(nonce: str = "ledger-nonce-1"):
    secret = bytes([16, 32])
    shares = gk.split_secret(secret, slopes=[50, 60])
    metadata_a = {
        "version": 1,
        "type": gk.ATTACHMENT_A_TYPE,
        "nonce": nonce,
        "share_a": list(shares.share_a),
        "secret_sha256": hashlib.sha256(secret).hexdigest(),
        "core_operators": list(gk.CORE_OPERATORS),
    }
    token_b = {
        "version": 1,
        "type": gk.ATTACHMENT_B_TYPE,
        "nonce": nonce,
        "share_b": list(shares.share_b),
        "issued_at": "2026-12-27T00:00:00Z",
        "ttl_seconds": 3600,
        "max_turns": 3,
        "allowed_scopes": ["final_answer_only"],
        "redaction_mask": [],
        "anti_leak_ceiling": 0.05,
        "rendering_schema": {
            "language": "en",
            "final_marker": "FINAL:",
            "instructions": "End with FINAL: <answer>",
        },
    }
    return metadata_a, token_b, secret, shares


def test_ledger_sequential_consume_used_turns_and_snapshot():
    ledger = gk.SessionLedger()
    assert ledger.used_turns("n") == ()
    assert ledger.snapshot() == {}
    for turn in (1, 2, 3):
        ledger.consume("n", turn, 3)
        assert ledger.used_turns("n") == tuple(range(1, turn + 1))
    assert ledger.snapshot() == {"n": [1, 2, 3]}
    copy = ledger.snapshot()
    copy["n"].append(4)
    copy["other"] = [1]
    assert ledger.snapshot() == {"n": [1, 2, 3]}

    with pytest.raises(ValueError):
        ledger.used_turns("")


def test_ledger_rejects_replayed_and_out_of_order_turns():
    ledger = gk.SessionLedger()
    ledger.consume("n", 1, 5)
    with pytest.raises(gk.TurnReplayError):
        ledger.consume("n", 1, 5)
    assert ledger.used_turns("n") == (1,)

    with pytest.raises(gk.TurnReplayError):
        ledger.consume("n", 3, 5)
    assert ledger.used_turns("n") == (1,)

    other = gk.SessionLedger()
    with pytest.raises(gk.TurnReplayError):
        other.consume("fresh", 2, 5)
    assert other.snapshot() == {}


def test_ledger_turn_limit_and_argument_validation_do_not_mutate():
    ledger = gk.SessionLedger()
    ledger.consume("n", 1, 3)
    with pytest.raises(gk.TurnLimitError):
        ledger.consume("n", 4, 3)
    assert ledger.used_turns("n") == (1,)
    assert ledger.snapshot() == {"n": [1]}

    for nonce, turn, max_turns in (
        ("", 2, 3),
        (None, 2, 3),
        ("n", 0, 3),
        ("n", -1, 3),
        ("n", True, 3),
        ("n", "2", 3),
        ("n", 2, 0),
        ("n", 2, -1),
        ("n", 2, True),
        ("n", 2, "3"),
    ):
        with pytest.raises(ValueError):
            ledger.consume(nonce, turn, max_turns)  # type: ignore[arg-type]
    assert ledger.snapshot() == {"n": [1]}


def test_ledger_persistence_roundtrip(tmp_path):
    ledger_path = tmp_path / "nested" / "ledger.json"
    assert not ledger_path.parent.exists()
    metadata_a, token_b, secret, shares = build_ledger_pair()
    ledger = gk.SessionLedger(ledger_path)
    ledger.consume(token_b["nonce"], 1, token_b["max_turns"])
    assert ledger_path.is_file()
    assert list(ledger_path.parent.glob("*.tmp")) == []

    raw = ledger_path.read_text(encoding="utf-8")
    persisted = json.loads(raw)
    assert persisted == {
        "version": gk.LEDGER_VERSION,
        "nonces": {token_b["nonce"]: [1]},
    }
    assert secret.hex() not in raw
    assert json.dumps(token_b["share_b"]) not in raw
    for value in list(shares.share_a) + list(shares.share_b):
        assert str(value) not in raw

    reloaded = gk.SessionLedger(ledger_path)
    assert reloaded.used_turns(token_b["nonce"]) == (1,)
    assert reloaded.used_turns("unknown") == ()
    with pytest.raises(gk.TurnReplayError):
        reloaded.consume(token_b["nonce"], 1, token_b["max_turns"])

    grant = gk.authorize_english(
        metadata_a,
        token_b,
        now=datetime(2026, 12, 27, 0, 30, tzinfo=UTC),
        turn=2,
        ledger=reloaded,
    )
    assert grant.turn == 2
    assert gk.SessionLedger(ledger_path).snapshot() == {
        token_b["nonce"]: [1, 2]
    }


def test_ledger_loads_existing_valid_file(tmp_path):
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(
        json.dumps({"version": 1, "nonces": {"a": [1, 2], "b": []}}),
        encoding="utf-8",
    )
    ledger = gk.SessionLedger(ledger_path)
    assert ledger.used_turns("a") == (1, 2)
    assert ledger.used_turns("b") == ()
    assert ledger.snapshot() == {"a": [1, 2], "b": []}


@pytest.mark.parametrize(
    "content",
    [
        b"{not-json",
        b"\xff\xfe\x00",
        b"[]",
        b'"text"',
        json.dumps({"version": 2, "nonces": {}}).encode(),
        json.dumps({"version": True, "nonces": {}}).encode(),
        json.dumps({"version": "1", "nonces": {}}).encode(),
        json.dumps({"version": 1}).encode(),
        json.dumps({"version": 1, "nonces": []}).encode(),
        json.dumps({"version": 1, "nonces": {"": [1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": "1"}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": 1}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [0]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [-1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [True]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": ["1"]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1.0]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [2]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1, 3]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1, 1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [2, 1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1, 2, 4]}}).encode(),
    ],
)
def test_corrupt_or_invalid_ledger_files_raise_format_error(tmp_path, content):
    ledger_path = tmp_path / "bad-ledger.json"
    ledger_path.write_bytes(content)
    with pytest.raises(gk.LedgerFormatError):
        gk.SessionLedger(ledger_path)


def test_ledger_directory_and_persistence_failures(tmp_path):
    with pytest.raises(gk.LedgerFormatError):
        gk.SessionLedger(tmp_path)

    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    ledger = gk.SessionLedger(blocker / "ledger.json")
    with pytest.raises(gk.LedgerFormatError):
        ledger.consume("n", 1, 3)
    assert ledger.snapshot() == {}


def test_authorize_failures_do_not_consume_ledger():
    metadata_a, token_b, _ = build_pair()
    now = datetime(2026, 12, 27, 0, 30, tzinfo=UTC)
    issued = datetime(2026, 12, 27, 0, 0, tzinfo=UTC)
    ledger = gk.SessionLedger()

    with pytest.raises(gk.NonceMismatchError):
        gk.authorize_english(
            metadata_a,
            dict(token_b, nonce="other"),
            now=now,
            turn=1,
            ledger=ledger,
        )
    with pytest.raises(gk.TokenExpiredError):
        gk.authorize_english(
            metadata_a,
            token_b,
            now=issued + timedelta(seconds=3600),
            turn=1,
            ledger=ledger,
        )
    with pytest.raises(gk.ScopeDeniedError):
        gk.authorize_english(
            metadata_a,
            token_b,
            now=now,
            turn=1,
            requested_scope="full",
            ledger=ledger,
        )
    tampered = dict(token_b, share_b=list(token_b["share_b"]))
    tampered["share_b"][0] = (tampered["share_b"][0] + 1) % 257
    with pytest.raises(gk.ShareMismatchError):
        gk.authorize_english(
            metadata_a, tampered, now=now, turn=1, ledger=ledger
        )
    with pytest.raises(gk.TurnLimitError):
        gk.authorize_english(
            metadata_a, token_b, now=now, turn=4, ledger=ledger
        )
    assert ledger.snapshot() == {}
    assert ledger.used_turns("n1") == ()


def test_authorize_with_ledger_minted_attachments_and_replay(tmp_path):
    summary = gk.mint_session(
        tmp_path,
        password=TEST_PASSWORD,
        ttl_seconds=3600,
        max_turns=10,
        now=datetime(2026, 12, 27, 21, 0, tzinfo=UTC),
    )
    attachment_a = gk.load_attachment_a(summary["obsidian_codex"])
    attachment_b = gk.load_attachment_b(
        summary["aegis_seal"], password=TEST_PASSWORD
    )
    now = datetime(2026, 12, 27, 21, 30, tzinfo=UTC)
    ledger = gk.SessionLedger()

    first = gk.authorize_english(
        attachment_a, attachment_b, now=now, turn=1, ledger=ledger
    )
    second = gk.authorize_english(
        attachment_a, attachment_b, now=now, turn=2, ledger=ledger
    )
    assert len(first.secret) == 32
    assert second.secret == first.secret
    assert first.turn == 1
    assert second.turn == 2
    assert ledger.used_turns(grant_nonce := first.nonce) == (1, 2)
    assert grant_nonce == summary["nonce"]

    with pytest.raises(gk.TurnReplayError):
        gk.authorize_english(
            attachment_a, attachment_b, now=now, turn=1, ledger=ledger
        )
    assert ledger.used_turns(first.nonce) == (1, 2)

    with pytest.raises(gk.TurnReplayError):
        gk.authorize_english(
            attachment_a, attachment_b, now=now, turn=4, ledger=ledger
        )
    assert ledger.used_turns(first.nonce) == (1, 2)


def test_cli_check_attachments_with_ledger_succeeds_then_rejects_replay(
    tmp_path, capsys
):
    ledger_path = tmp_path / "cli-ledger.json"
    session_dir = tmp_path / "session"
    gk.mint_session(
        session_dir,
        password=TEST_PASSWORD,
        ttl_seconds=3600,
        max_turns=10,
        now=datetime(2026, 12, 27, 21, 0, tzinfo=UTC),
    )
    attachment_a = session_dir / "obsidian_codex.md"
    attachment_b = session_dir / "aegis_seal.sealed.json"
    pw_file = tmp_path / "pw.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    token_b = gk.load_attachment_b(attachment_b, password=TEST_PASSWORD)
    attachment_a_obj = gk.load_attachment_a(attachment_a)
    secret = gk.reconstruct_secret(
        attachment_a_obj.metadata["share_a"], token_b["share_b"]
    )
    args = [
        "check-attachments",
        str(attachment_a),
        str(attachment_b),
        "--password-file",
        str(pw_file),
        "--now",
        "2026-12-27T21:30:00Z",
        "--turn",
        "1",
        "--ledger",
        str(ledger_path),
    ]

    rc = gk.main(args)
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert TEST_PASSWORD not in captured.out
    summary = json.loads(captured.out)
    assert summary["status"] == "OK"
    assert summary["turn"] == 1
    assert summary["ledger"] == str(ledger_path)
    assert summary["turns_used_for_nonce"] == 1
    assert "share_b" not in captured.out
    assert secret.hex() not in captured.out
    assert json.dumps(token_b["share_b"]) not in captured.out

    ledger_raw = ledger_path.read_text(encoding="utf-8")
    assert secret.hex() not in ledger_raw
    assert "share_b" not in ledger_raw
    assert json.dumps(token_b["share_b"]) not in ledger_raw
    assert TEST_PASSWORD not in ledger_raw
    assert json.loads(ledger_raw) == {
        "version": 1,
        "nonces": {token_b["nonce"]: [1]},
    }

    rc = gk.main(args)
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert "turn already consumed" in captured.err
    assert secret.hex() not in captured.out
    assert secret.hex() not in captured.err
    assert TEST_PASSWORD not in captured.out
    assert TEST_PASSWORD not in captured.err
    assert json.loads(ledger_path.read_text(encoding="utf-8")) == {
        "version": 1,
        "nonces": {token_b["nonce"]: [1]},
    }

    next_args = list(args)
    turn_index = next_args.index("--turn") + 1
    next_args[turn_index] = "2"
    rc = gk.main(next_args)
    captured = capsys.readouterr()
    assert rc == 0
    assert json.loads(captured.out)["turns_used_for_nonce"] == 2


def test_load_attachment_b_rejects_plaintext_json_even_with_password(tmp_path):
    _, token_b, _ = build_pair()
    path = tmp_path / "attachment_b.json"
    path.write_text(json.dumps(token_b), encoding="utf-8")
    with pytest.raises(gk.AttachmentFormatError, match="sealed Aegis Seal"):
        gk.load_attachment_b(path, password=TEST_PASSWORD)
    with pytest.raises(gk.AttachmentFormatError, match="sealed Aegis Seal"):
        gk.load_attachment_b(path)


def test_load_attachment_b_password_sources_and_failures(tmp_path, monkeypatch):
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV, raising=False)
    metadata_a, token_b, _ = build_pair()
    path = tmp_path / "aegis_seal.sealed.json"
    sealing.write_sealed_token(path, token_b, TEST_PASSWORD)

    with pytest.raises(gk.AttachmentPasswordError) as excinfo:
        gk.load_attachment_b(path)
    assert TEST_PASSWORD not in str(excinfo.value)

    with pytest.raises(gk.AttachmentPasswordError) as excinfo:
        gk.load_attachment_b(path, password="wrong-pass")
    assert TEST_PASSWORD not in str(excinfo.value)
    assert "wrong-pass" not in str(excinfo.value)

    with pytest.raises(gk.AttachmentPasswordError):
        gk.load_attachment_b(path, password="")

    assert gk.load_attachment_b(path, password=TEST_PASSWORD) == token_b

    monkeypatch.setenv(sealing.DEFAULT_PASSWORD_ENV, TEST_PASSWORD)
    assert gk.load_attachment_b(path) == token_b
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV, raising=False)

    pw_file = tmp_path / "pw.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    assert gk.load_attachment_b(path, password_file=pw_file) == token_b

    stripped_file = tmp_path / "pw-stripped.txt"
    stripped_file.write_text(TEST_PASSWORD.rstrip(" ") + "\n", encoding="utf-8")
    with pytest.raises(gk.AttachmentPasswordError):
        gk.load_attachment_b(path, password_file=stripped_file)


def test_tampered_or_malformed_sealed_attachment_b_fails_closed(tmp_path):
    metadata_a, token_b, _ = build_pair()
    path = tmp_path / "aegis_seal.sealed.json"
    sealing.write_sealed_token(path, token_b, TEST_PASSWORD)

    envelope = json.loads(path.read_text(encoding="utf-8"))
    raw = envelope["cipher"]["ciphertext"]
    envelope["cipher"]["ciphertext"] = ("A" if raw[0] != "A" else "B") + raw[1:]
    path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(gk.AttachmentPasswordError) as excinfo:
        gk.load_attachment_b(path, password=TEST_PASSWORD)
    assert TEST_PASSWORD not in str(excinfo.value)
    assert "Aegis Seal" in str(excinfo.value)

    sealed_envelope = sealing.seal_token(token_b, TEST_PASSWORD)
    sealed_envelope["cipher"]["name"] = "AES-128-GCM"
    path.write_text(json.dumps(sealed_envelope), encoding="utf-8")
    with pytest.raises(gk.AttachmentFormatError) as excinfo:
        gk.load_attachment_b(path, password=TEST_PASSWORD)
    assert TEST_PASSWORD not in str(excinfo.value)


def test_mint_session_seals_attachment_b_without_plaintext_artifacts(tmp_path):
    issued = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    summary = gk.mint_session(
        tmp_path,
        password=TEST_PASSWORD,
        ttl_seconds=120,
        max_turns=5,
        now=issued,
    )
    assert summary["sealed"] is True
    path_a = tmp_path / "obsidian_codex.md"
    path_b = tmp_path / "aegis_seal.sealed.json"
    assert Path(summary["obsidian_codex"]) == path_a
    assert Path(summary["aegis_seal"]) == path_b
    assert not (tmp_path / "attachment_a.md").exists()
    assert not (tmp_path / "attachment_b.json").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "aegis_seal.sealed.json",
        "obsidian_codex.md",
    ]
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))

    sealed_text = path_b.read_text(encoding="utf-8")
    a_text = path_a.read_text(encoding="utf-8")
    envelope = json.loads(sealed_text)
    assert sealing.is_sealed_envelope(envelope)
    assert "share_b" not in sealed_text
    assert "share_b" not in a_text
    assert "rendering_schema" not in sealed_text
    assert TEST_PASSWORD not in sealed_text
    assert TEST_PASSWORD not in a_text
    assert TEST_PASSWORD not in json.dumps(summary)

    token_b = gk.load_attachment_b(path_b, password=TEST_PASSWORD)
    attachment_a = gk.load_attachment_a(path_a)
    secret = gk.reconstruct_secret(
        attachment_a.metadata["share_a"], token_b["share_b"]
    )
    secret_hex = secret.hex()
    assert token_b["nonce"] not in sealed_text
    assert json.dumps(token_b["share_b"]) not in sealed_text
    assert secret_hex not in sealed_text
    assert secret not in path_b.read_bytes()
    assert token_b["rendering_schema"] == gk.DEFAULT_RENDERING_SCHEMA
    summary_text = json.dumps(summary)
    assert "share_b" not in summary_text
    assert secret_hex not in summary_text
    assert secret not in summary_text.encode("utf-8")


def test_mint_session_rendering_schema_override_and_validation(tmp_path):
    issued = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    custom = {
        "language": "en",
        "final_marker": "ANSWER:",
        "instructions": "End with ANSWER: <value>",
    }
    summary = gk.mint_session(
        tmp_path / "custom",
        password=TEST_PASSWORD,
        rendering_schema=custom,
        ttl_seconds=60,
        max_turns=3,
        now=issued,
    )
    token_b = gk.load_attachment_b(
        summary["aegis_seal"], password=TEST_PASSWORD
    )
    assert token_b["rendering_schema"] == custom
    assert token_b["rendering_schema"] is not custom

    with pytest.raises(gk.AttachmentFormatError):
        gk.mint_session(
            tmp_path / "invalid",
            password=TEST_PASSWORD,
            rendering_schema={"language": "en"},
            now=issued,
        )
    assert not (tmp_path / "invalid").exists()


def test_mint_session_requires_non_empty_passphrase(tmp_path, monkeypatch):
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV, raising=False)
    issued = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    with pytest.raises(gk.AttachmentPasswordError):
        gk.mint_session(tmp_path / "no-pass", ttl_seconds=60, now=issued)
    with pytest.raises(gk.AttachmentPasswordError):
        gk.mint_session(
            tmp_path / "empty-pass",
            password="",
            ttl_seconds=60,
            now=issued,
        )
    assert not (tmp_path / "no-pass").exists()
    assert not (tmp_path / "empty-pass").exists()

    pw_file = tmp_path / "pw.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    summary = gk.mint_session(
        tmp_path / "via-file",
        password_file=pw_file,
        ttl_seconds=60,
        now=issued,
    )
    assert summary["sealed"] is True
    assert gk.load_attachment_b(
        summary["aegis_seal"], password=TEST_PASSWORD
    )["nonce"] == summary["nonce"]


def test_cli_mint_session_requires_passphrase(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV, raising=False)
    rc = gk.main(["mint-session", "--out-dir", str(tmp_path / "missing")])
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert captured.out == ""
    assert TEST_PASSWORD not in captured.err
    assert not (tmp_path / "missing").exists()


def test_cli_check_attachments_rejects_wrong_or_missing_passphrase(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV, raising=False)
    session_dir = tmp_path / "session"
    gk.mint_session(
        session_dir,
        password=TEST_PASSWORD,
        ttl_seconds=300,
        max_turns=5,
        now=datetime(2026, 12, 27, 12, 0, tzinfo=UTC),
    )
    attachment_a = session_dir / "obsidian_codex.md"
    attachment_b = session_dir / "aegis_seal.sealed.json"
    base = [
        "check-attachments",
        str(attachment_a),
        str(attachment_b),
        "--now",
        "2026-12-27T12:00:01Z",
        "--turn",
        "1",
    ]

    rc = gk.main(base)
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert captured.out == ""
    assert TEST_PASSWORD not in captured.err

    wrong_file = tmp_path / "wrong.txt"
    wrong_file.write_text(TEST_PASSWORD.rstrip(" ") + "\n", encoding="utf-8")
    rc = gk.main(base + ["--password-file", str(wrong_file)])
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert captured.out == ""
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out
    assert "wrong.txt" not in captured.out

    pw_file = tmp_path / "pw.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    rc = gk.main(base + ["--password-file", str(pw_file)])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert TEST_PASSWORD not in captured.out
    assert "share_b" not in captured.out
    summary = json.loads(captured.out)
    assert summary["status"] == "OK"
    token_b = gk.load_attachment_b(attachment_b, password=TEST_PASSWORD)
    attachment_a_obj = gk.load_attachment_a(attachment_a)
    secret = gk.reconstruct_secret(
        attachment_a_obj.metadata["share_a"], token_b["share_b"]
    )
    assert secret.hex() not in captured.out
    assert json.dumps(token_b["share_b"]) not in captured.out

    monkeypatch.setenv(sealing.DEFAULT_PASSWORD_ENV, TEST_PASSWORD)
    rc = gk.main(base)
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert TEST_PASSWORD not in captured.out
    assert secret.hex() not in captured.out
    assert json.loads(captured.out)["nonce"] == token_b["nonce"]
