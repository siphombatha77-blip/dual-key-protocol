import json
import os

import pytest

import sealing

TEST_PASSWORD = "Test_NaVig@tor "  # includes underscore and trailing space


def sample_token():
    return {
        "version": 1,
        "type": "dual-key-capability",
        "nonce": "demo-nonce",
        "share_b": [1, 2, 3, 4],
        "rendering_schema": {"language": "en", "final_marker": "FINAL:"},
    }


def test_seal_unseal_roundtrip_preserves_exact_trailing_space_passphrase():
    token = sample_token()
    envelope = sealing.seal_token(token, TEST_PASSWORD)
    assert envelope["type"] == sealing.SEAL_TYPE
    assert envelope["version"] == 1
    assert envelope["seal"] == sealing.SEAL_SCHEME
    assert envelope["kdf"]["n"] == sealing.SCRYPT_N
    assert envelope["kdf"]["n"] >= 32768
    assert sealing.unseal_token(envelope, TEST_PASSWORD) == token
    with pytest.raises(sealing.SealAuthenticationError):
        sealing.unseal_token(envelope, TEST_PASSWORD.rstrip(" "))
    with pytest.raises(sealing.SealAuthenticationError):
        sealing.unseal_token(envelope, TEST_PASSWORD + " ")


def test_envelope_has_no_plaintext_or_password():
    token = sample_token()
    envelope = sealing.seal_token(token, TEST_PASSWORD)
    text = json.dumps(envelope)
    assert TEST_PASSWORD not in text
    assert "share_b" not in text
    assert "demo-nonce" not in text
    assert "rendering_schema" not in text
    assert len(envelope["cipher"]["ciphertext"]) > 0


def test_seal_is_randomized():
    token = sample_token()
    first = sealing.seal_token(token, TEST_PASSWORD)
    second = sealing.seal_token(token, TEST_PASSWORD)
    assert first["kdf"]["salt"] != second["kdf"]["salt"]
    assert first["cipher"]["nonce"] != second["cipher"]["nonce"]
    assert first["cipher"]["ciphertext"] != second["cipher"]["ciphertext"]
    assert sealing.unseal_token(first, TEST_PASSWORD) == token
    assert sealing.unseal_token(second, TEST_PASSWORD) == token


def test_tampering_and_wrong_shapes_rejected():
    envelope = sealing.seal_token(sample_token(), TEST_PASSWORD)
    tampered = json.loads(json.dumps(envelope))
    raw = tampered["cipher"]["ciphertext"]
    tampered["cipher"]["ciphertext"] = ("A" if raw[0] != "A" else "B") + raw[1:]
    with pytest.raises(sealing.SealAuthenticationError):
        sealing.unseal_token(tampered, TEST_PASSWORD)

    for mutation in (
        lambda e: e.update({"version": 2}),
        lambda e: e.update({"type": "other"}),
        lambda e: e.update({"seal": "weak"}),
        lambda e: e["kdf"].update({"n": 2**10}),
        lambda e: e["kdf"].update({"r": 1}),
        lambda e: e["kdf"].update({"p": 0}),
        lambda e: e["kdf"].update({"dklen": 16}),
        lambda e: e["kdf"].update({"salt": "not-base64!"}),
        lambda e: e["kdf"].update({"salt": "AAAA"}),
        lambda e: e["cipher"].update({"name": "AES-128"}),
        lambda e: e["cipher"].update({"nonce": "AAAA"}),
        lambda e: e["cipher"].update({"nonce": "not-base64!"}),
        lambda e: e["cipher"].update({"ciphertext": "AAAA"}),
        lambda e: e["cipher"].update({"ciphertext": "not-base64!"}),
    ):
        bad = json.loads(json.dumps(envelope))
        mutation(bad)
        with pytest.raises(sealing.SealFormatError):
            sealing.unseal_token(bad, TEST_PASSWORD)

    with pytest.raises(sealing.SealFormatError):
        sealing.unseal_token([], TEST_PASSWORD)
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.unseal_token(envelope, "")
    with pytest.raises(TypeError):
        sealing.seal_token([], TEST_PASSWORD)
    with pytest.raises(TypeError):
        sealing.seal_bytes("not-bytes", TEST_PASSWORD)


def test_file_roundtrip_is_atomic_and_leaves_no_plaintext(tmp_path):
    source = tmp_path / "plain.json"
    sealed = tmp_path / "aegis_seal.sealed.json"
    source.write_text(json.dumps(sample_token()), encoding="utf-8")

    sealing.seal_file(source, sealed, TEST_PASSWORD)
    assert sealing.unseal_token(json.loads(sealed.read_text("utf-8")), TEST_PASSWORD) == sample_token()
    assert sealing.unseal_file(sealed, TEST_PASSWORD)
    assert not list(tmp_path.glob("*.tmp"))

    token = sample_token()
    target = tmp_path / "direct.sealed.json"
    sealing.write_sealed_token(target, token, TEST_PASSWORD)
    assert sealing.read_sealed_token(target, TEST_PASSWORD) == token
    assert not list(tmp_path.glob(".*.tmp"))

    with pytest.raises(sealing.SealFormatError):
        sealing.read_sealed_token(source, TEST_PASSWORD)
    with pytest.raises(sealing.SealFormatError):
        sealing.unseal_file(tmp_path / "missing.json", TEST_PASSWORD)


def test_password_file_preserves_trailing_space_but_strips_newline(tmp_path):
    path = tmp_path / "pw.txt"
    path.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    assert sealing.resolve_password(password_file=path) == TEST_PASSWORD

    win_path = tmp_path / "pw-crlf.txt"
    win_path.write_bytes((TEST_PASSWORD + "\r\n").encode("utf-8"))
    assert sealing.resolve_password(password_file=win_path) == TEST_PASSWORD

    empty = tmp_path / "empty.txt"
    empty.write_text("\n", encoding="utf-8")
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.resolve_password(password_file=empty)

    two_lines = tmp_path / "two-lines.txt"
    two_lines.write_text("one\ntwo\n", encoding="utf-8")
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.resolve_password(password_file=two_lines)


def test_resolve_password_precedence_and_errors(monkeypatch, tmp_path):
    monkeypatch.setenv(sealing.DEFAULT_PASSWORD_ENV, "env-pass ")
    assert sealing.resolve_password("explicit") == "explicit"
    assert sealing.resolve_password() == "env-pass "
    file_path = tmp_path / "pw.txt"
    file_path.write_text("file-pass \n", encoding="utf-8")
    assert sealing.resolve_password(password_file=file_path) == "file-pass "
    monkeypatch.delenv(sealing.DEFAULT_PASSWORD_ENV)
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.resolve_password(allow_prompt=False)
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.resolve_password("", allow_prompt=False)
    with pytest.raises(sealing.PasswordRequiredError):
        sealing.resolve_password(password_file=tmp_path / "missing.txt")


def test_error_messages_never_include_passphrase():
    secret_pass = "Very_Secret@Pass 123 "
    envelope = sealing.seal_token(sample_token(), secret_pass)
    bad = json.loads(json.dumps(envelope))
    bad["cipher"]["ciphertext"] = "A" * len(bad["cipher"]["ciphertext"])
    with pytest.raises(sealing.SealError) as excinfo:
        sealing.unseal_token(bad, secret_pass)
    assert secret_pass not in str(excinfo.value)
    with pytest.raises(sealing.SealError) as excinfo:
        sealing.unseal_token(envelope, "wrong-pass")
    assert "wrong-pass" not in str(excinfo.value)
