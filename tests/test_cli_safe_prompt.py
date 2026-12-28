import base64
import builtins
import contextlib
import io
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import sealing
from onyx import cli
from onyx.crypto import recovery, vault
from onyx.crypto.keytree import COMPARTMENTS
from onyx.crypto.vault import VaultAuthenticationError
from onyx.state.ledger import Ledger

PASSWORD = "Test_NaVig@tor "
ALT_PASSWORD = "Rotated_NaVig@tor "
ALT_PASSWORD_2 = "Restored_NaVig@tor "


class FakeTty(io.StringIO):
    def __init__(self, tty: bool = True, initial: str = ""):
        super().__init__(initial)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def install_streams(monkeypatch, *, stdin_tty=False, stdout_tty=False):
    stdin = FakeTty(stdin_tty)
    stdout = FakeTty(stdout_tty)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    return stdin, stdout, stderr


def no_streams(monkeypatch):
    return install_streams(monkeypatch, stdin_tty=False, stdout_tty=False)


def write_password(path: Path, value: str) -> Path:
    path.write_text(value + "\n", encoding="utf-8")
    return path


def assert_no_secret(text: str, *secrets_to_check: str) -> None:
    for secret in secrets_to_check:
        assert secret not in text


def assert_no_mnemonics(text: str, mnemonics) -> None:
    for mnemonic in mnemonics:
        assert mnemonic not in text
        words = mnemonic.split()
        for start in range(0, len(words), 5):
            assert " ".join(words[start : start + 5]) not in text


def extract_box_passphrase(text: str) -> tuple[str, int]:
    passphrase = None
    count = None
    for line in text.splitlines():
        if "| Passphrase: " in line:
            body = line.split("| Passphrase: ", 1)[1]
            passphrase = body.rsplit(" |", 1)[0].rstrip()
        if "Character count: " in line:
            match = re.search(r"Character count: (\d+)", line)
            if match:
                count = int(match.group(1))
    assert passphrase is not None
    assert count is not None
    return passphrase, count


@pytest.fixture(scope="module")
def session_state(tmp_path_factory):
    base = tmp_path_factory.mktemp("onyx-cli-session")
    vault_path = base / "aegis_master.sealed.json"
    pwd_file = write_password(base / "pass.txt", PASSWORD)
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(
            [
                "init",
                str(vault_path),
                "--password-file",
                str(pwd_file),
                "--no-recovery",
                "--max-turns",
                "7",
                "--valid-days",
                "30",
            ]
        )
    contents = vault.open_vault(vault_path, PASSWORD)
    ledger_path = Path(str(vault_path) + ".ledger.sqlite3")
    return SimpleNamespace(
        base=base,
        vault_path=vault_path,
        pwd_file=pwd_file,
        ledger_path=ledger_path,
        contents=contents,
        rc=rc,
        out=out.getvalue(),
        err=err.getvalue(),
    )


@pytest.fixture(scope="module")
def session_cards(session_state):
    return recovery.split_master_key(
        session_state.contents.k_master, vault_id=session_state.contents.sid
    )


def test_passphrase_generation_shape_entropy_and_uniqueness():
    generated = [cli.generate_memorable_passphrase() for _ in range(100)]
    assert len(set(generated)) == len(generated)
    for passphrase in generated:
        assert passphrase == passphrase.strip()
        assert passphrase == passphrase.strip(" \t\r\n")
        tokens = passphrase.split(" ")
        assert 4 <= len(tokens) <= 5
        assert len(set(tokens)) == len(tokens)
        for token in tokens:
            assert token
            assert token.isascii()
            assert token.isalpha()
            assert token.islower()
        assert (
            cli.estimate_memorable_passphrase_entropy_bits(len(tokens)) >= 64.0
        )


def assert_no_passphrase_fragments(text: str, passphrase: str) -> None:
    assert passphrase not in text
    for token in passphrase.split():
        assert token not in text
        for start in range(0, max(len(token) - 3, 0)):
            assert token[start : start + 4] not in text


def test_confirmation_box_exact_contents_and_whitespace_warning():
    plain = "bavok mirtan soltek"
    box = cli.format_passphrase_confirmation_box(plain, source="generated")
    assert f"Passphrase: {plain}" in box
    assert str(len(plain)) in box
    assert "Character count: 19" in box
    assert "Source: generated" in box
    assert "LOCAL TERMINAL ONLY" in box
    assert "leading/trailing whitespace" not in box
    assert "\x1b[1m" in box

    spaced = "  zqxv blorf  "
    box2 = cli.format_passphrase_confirmation_box(spaced, source="interactive")
    assert "Passphrase:" not in box2
    assert_no_passphrase_fragments(box2, spaced)
    assert f"Character count: {len(spaced)}" in box2
    assert "Source: interactive" in box2
    assert "LOCAL TERMINAL ONLY" in box2
    assert "leading/trailing whitespace" in box2
    assert "PRESERVE EXACTLY" in box2

    file_plain = "zqxv-blrt-98765"
    box3 = cli.format_passphrase_confirmation_box(
        file_plain, source="password-file"
    )
    assert "Passphrase:" not in box3
    assert_no_passphrase_fragments(box3, file_plain)
    assert f"Character count: {len(file_plain)}" in box3
    assert "Source: password-file" in box3
    assert "LOCAL TERMINAL ONLY" in box3
    assert "leading/trailing whitespace" not in box3

    other_plain = "zqxv-blrft-quux"
    box4 = cli.format_passphrase_confirmation_box(other_plain, source="other")
    assert "Passphrase:" not in box4
    assert_no_passphrase_fragments(box4, other_plain)
    assert f"Character count: {len(other_plain)}" in box4
    assert "Source: other" in box4

    with pytest.raises(ValueError) as excinfo:
        cli.format_passphrase_confirmation_box("bad\nvalue")
    assert "bad" not in str(excinfo.value)
    with pytest.raises(ValueError) as excinfo_cr:
        cli.format_passphrase_confirmation_box("bad\rvalue")
    assert "bad" not in str(excinfo_cr.value)
    with pytest.raises(ValueError) as excinfo_empty:
        cli.format_passphrase_confirmation_box("")
    assert "bad" not in str(excinfo_empty.value)


def test_print_box_refuses_non_tty_and_writes_fake_tty(monkeypatch):
    monkeypatch.setattr(sys, "stdout", FakeTty(False))
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    with pytest.raises(cli.CliTtyError):
        cli.print_passphrase_confirmation_box("secret words here")
    assert sys.stdout.getvalue() == ""
    assert sys.stderr.getvalue() == ""

    fake = FakeTty(True)
    monkeypatch.setattr(sys, "stdout", fake)
    cli.print_passphrase_confirmation_box("secret words here", source="generated")
    text = fake.getvalue()
    assert "secret words here" in text
    assert "Character count: 17" in text
    assert "LOCAL TERMINAL ONLY" in text

    fake_interactive = FakeTty(True)
    monkeypatch.setattr(sys, "stdout", fake_interactive)
    manual = "zqxv blorf quux"
    cli.print_passphrase_confirmation_box(manual, source="interactive")
    interactive_text = fake_interactive.getvalue()
    assert "Passphrase:" not in interactive_text
    assert_no_passphrase_fragments(interactive_text, manual)
    assert f"Character count: {len(manual)}" in interactive_text
    assert "Source: interactive" in interactive_text
    assert "LOCAL TERMINAL ONLY" in interactive_text

    fake_file = FakeTty(True)
    monkeypatch.setattr(sys, "stdout", fake_file)
    file_secret = "zqxv-blrft-98765"
    cli.print_passphrase_confirmation_box(file_secret, source="password-file")
    file_text = fake_file.getvalue()
    assert "Passphrase:" not in file_text
    assert_no_passphrase_fragments(file_text, file_secret)
    assert f"Character count: {len(file_secret)}" in file_text
    assert "Source: password-file" in file_text
    assert "LOCAL TERMINAL ONLY" in file_text


def test_version_help_and_no_password_flag(monkeypatch, tmp_path):
    _, out, err = install_streams(monkeypatch)
    assert cli.main(["--version"]) == 0
    assert out.getvalue().strip() == "onyx 1.0.0"
    assert err.getvalue() == ""

    _, out2, err2 = install_streams(monkeypatch)
    assert cli.main(["--help"]) == 0
    help_text = out2.getvalue()
    for command in ("init", "reseal", "rotate", "migrate-legacy", "recovery"):
        assert command in help_text
    assert re.search(r"--password(?!-)", help_text) is None
    assert err2.getvalue() == ""

    target = tmp_path / "should_not_exist.json"
    _, out3, err3 = install_streams(monkeypatch)
    rc = cli.main(
        ["--password", "SuperSecret123", "init", str(target), "--no-recovery"]
    )
    assert rc != 0
    assert not target.exists()
    assert "SuperSecret123" not in err3.getvalue()
    assert "SuperSecret123" not in out3.getvalue()


def test_init_with_password_file_creates_vault_ledger_and_master_seal(
    session_state, test_password
):
    assert test_password == PASSWORD
    assert session_state.rc == 0
    assert session_state.err == ""
    assert session_state.vault_path.exists()
    assert session_state.ledger_path.exists()
    assert session_state.ledger_path == Path(
        str(session_state.vault_path) + ".ledger.sqlite3"
    )
    assert not list(session_state.base.glob("*.tmp"))
    combined = session_state.out + session_state.err
    assert_no_secret(combined, PASSWORD)
    k_b64 = base64.b64encode(session_state.contents.k_master).decode("ascii")
    assert_no_secret(combined, k_b64, session_state.contents.k_master.hex())
    assert str(session_state.vault_path) in session_state.out
    assert str(session_state.ledger_path) in session_state.out
    assert session_state.contents.sid in session_state.out
    assert f"master:{session_state.contents.sid}" in session_state.out

    with Ledger(session_state.ledger_path) as ledger:
        snapshot = ledger.snapshot()
    assert len(snapshot["seals"]) == 1
    seal = snapshot["seals"][0]
    assert seal["seal_id"] == f"master:{session_state.contents.sid}"
    assert seal["session_id"] == session_state.contents.sid
    assert seal["mode"] == "master"
    assert set(seal["allowed_compartments"]) == set(COMPARTMENTS)
    assert seal["max_turns"] == 7
    assert seal["turns_used"] == 0
    assert seal["last_turn_index"] == -1
    assert seal["exp_utc"] - seal["created_utc"] == 30 * 86400


def test_init_non_tty_failures_are_clean_and_create_nothing(monkeypatch, tmp_path):
    target = tmp_path / "vault.json"
    ledger = tmp_path / "vault.json.ledger.sqlite3"

    _, out, err = install_streams(monkeypatch)
    rc = cli.main(["init", str(target), "--no-recovery"])
    assert rc != 0
    assert out.getvalue() == ""
    assert err.getvalue().startswith("error: ")
    assert "Traceback" not in err.getvalue()
    assert not target.exists()
    assert not ledger.exists()

    _, out2, err2 = install_streams(monkeypatch)
    rc2 = cli.main(
        ["init", str(target), "--generate-passphrase", "--no-recovery"]
    )
    assert rc2 != 0
    assert out2.getvalue() == ""
    assert "TTY" in err2.getvalue() or "local" in err2.getvalue()
    assert not target.exists()

    pwd_file = write_password(tmp_path / "pw.txt", PASSWORD)
    _, out4, err4 = install_streams(monkeypatch)
    rc4 = cli.main(
        ["init", str(target), "--password-file", str(pwd_file), "--recovery"]
    )
    assert rc4 != 0
    assert out4.getvalue() == ""
    assert "TTY" in err4.getvalue() or "local" in err4.getvalue()
    assert not target.exists()


def test_init_generated_passphrase_flow_fake_tty_creates_vault(monkeypatch, tmp_path):
    target = tmp_path / "generated.sealed.json"
    stdin, out, err = install_streams(
        monkeypatch, stdin_tty=True, stdout_tty=True
    )
    monkeypatch.setattr(builtins, "input", lambda prompt="": "")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "unused-manual")
    rc = cli.main(["init", str(target), "--no-recovery"])
    assert rc == 0
    assert err.getvalue() == ""
    text = out.getvalue()
    assert "ONYX LOCAL TERMINAL CONFIRMATION BOX" in text
    assert "Source: generated" in text
    assert "unused-manual" not in text
    passphrase, char_count = extract_box_passphrase(text)
    assert len(passphrase) == char_count
    assert target.exists()
    assert Path(str(target) + ".ledger.sqlite3").exists()
    contents = vault.open_vault(target, passphrase)
    assert contents.sid in text
    assert passphrase not in err.getvalue()
    assert "LOCAL TERMINAL ONLY" in text


def test_init_manual_interactive_confirmation_redacts_passphrase(
    monkeypatch, tmp_path
):
    target = tmp_path / "manual.sealed.json"
    manual = "  Zqxv-Blrt-Kilo  "
    stdin, out, err = install_streams(
        monkeypatch, stdin_tty=True, stdout_tty=True
    )
    monkeypatch.setattr(builtins, "input", lambda prompt="": "manual")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": manual)
    rc = cli.main(["init", str(target), "--no-recovery"])
    assert rc == 0
    assert err.getvalue() == ""
    text = out.getvalue()
    combined = text + err.getvalue()
    assert "ONYX LOCAL TERMINAL CONFIRMATION BOX" in text
    assert "Source: interactive" in text
    assert f"Character count: {len(manual)}" in text
    assert "leading/trailing whitespace" in text
    assert "PRESERVE EXACTLY" in text
    assert "Passphrase:" not in text
    assert_no_secret(combined, manual, manual.strip())
    assert_no_passphrase_fragments(text, manual)
    assert target.exists()
    contents = vault.open_vault(target, manual)
    assert contents.sid in text


def test_init_password_file_tty_confirmation_redacts_passphrase(
    monkeypatch, tmp_path
):
    target = tmp_path / "password_file_tty.sealed.json"
    file_secret = "zqxv-blrft-98765"
    pwd_file = write_password(tmp_path / "pw.txt", file_secret)
    stdin, out, err = install_streams(
        monkeypatch, stdin_tty=False, stdout_tty=True
    )
    rc = cli.main(
        [
            "init",
            str(target),
            "--password-file",
            str(pwd_file),
            "--no-recovery",
        ]
    )
    assert rc == 0
    assert err.getvalue() == ""
    text = out.getvalue()
    combined = text + err.getvalue()
    assert "ONYX LOCAL TERMINAL CONFIRMATION BOX" in text
    assert "Source: password-file" in text
    assert f"Character count: {len(file_secret)}" in text
    assert "Passphrase:" not in text
    assert_no_secret(combined, file_secret)
    assert_no_passphrase_fragments(text, file_secret)
    assert target.exists()
    contents = vault.open_vault(target, file_secret)
    assert contents.sid in text


def test_reseal_old_fails_new_works_preserves_master_and_rotates_salt(monkeypatch, tmp_path, session_state):
    target = tmp_path / "reseal.sealed.json"
    shutil.copy2(session_state.vault_path, target)
    before = json.loads(target.read_text("utf-8"))
    old_pwd = write_password(tmp_path / "old.txt", PASSWORD)
    new_pwd = write_password(tmp_path / "new.txt", ALT_PASSWORD)
    _, out, err = install_streams(monkeypatch)
    rc = cli.main(
        [
            "reseal",
            str(target),
            "--old-password-file",
            str(old_pwd),
            "--new-password-file",
            str(new_pwd),
        ]
    )
    assert rc == 0
    combined = out.getvalue() + err.getvalue()
    assert_no_secret(combined, PASSWORD, ALT_PASSWORD)
    after = json.loads(target.read_text("utf-8"))
    assert after["kdf"]["salt"] != before["kdf"]["salt"]
    assert after["cipher"]["nonce"] != before["cipher"]["nonce"]
    with pytest.raises(VaultAuthenticationError):
        vault.open_vault(target, PASSWORD)
    contents = vault.open_vault(target, ALT_PASSWORD)
    assert contents.sid == session_state.contents.sid
    assert contents.k_master == session_state.contents.k_master
    assert f"Session ID: {contents.sid}" in out.getvalue()


def test_rotate_old_fails_new_works_and_reports_recovery_note(
    monkeypatch, tmp_path, session_state
):
    target = tmp_path / "rotate.sealed.json"
    shutil.copy2(session_state.vault_path, target)
    before = json.loads(target.read_text("utf-8"))
    old_pwd = write_password(tmp_path / "old.txt", PASSWORD)
    new_pwd = write_password(tmp_path / "new.txt", ALT_PASSWORD)
    _, out, err = install_streams(monkeypatch, stdin_tty=True, stdout_tty=True)
    rc = cli.main(
        [
            "rotate",
            str(target),
            "--old-password-file",
            str(old_pwd),
            "--new-password-file",
            str(new_pwd),
            "--recovery",
        ]
    )
    assert rc == 0
    text = out.getvalue()
    combined = text + err.getvalue()
    assert_no_secret(combined, PASSWORD, ALT_PASSWORD)
    assert text.count("ONYX RECOVERY CARD") == 3
    assert "existing recovery cards still correspond to the same K_master" in text
    after = json.loads(target.read_text("utf-8"))
    assert after["kdf"]["salt"] != before["kdf"]["salt"]
    assert after["cipher"]["nonce"] != before["cipher"]["nonce"]
    with pytest.raises(VaultAuthenticationError):
        vault.open_vault(target, PASSWORD)
    contents = vault.open_vault(target, ALT_PASSWORD)
    assert contents.sid == session_state.contents.sid
    assert contents.k_master == session_state.contents.k_master


def test_migrate_legacy_creates_v2_with_same_payload(monkeypatch, tmp_path, test_password):
    token = {
        "version": 1,
        "type": "dual-key-capability",
        "nonce": "demo-nonce",
        "share_b": [1, 2, 3, 4],
        "rendering_schema": {"language": "en", "final_marker": "FINAL:"},
    }
    expected = json.dumps(
        token, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    source = tmp_path / "legacy.sealed.json"
    sealing.write_sealed_token(source, token, test_password)
    dest = tmp_path / "migrated.sealed.json"
    old_pwd = write_password(tmp_path / "old.txt", test_password)
    new_pwd = write_password(tmp_path / "new.txt", ALT_PASSWORD)
    _, out, err = install_streams(monkeypatch)
    rc = cli.main(
        [
            "migrate-legacy",
            str(source),
            str(dest),
            "--old-password-file",
            str(old_pwd),
            "--new-password-file",
            str(new_pwd),
        ]
    )
    assert rc == 0
    combined = out.getvalue() + err.getvalue()
    assert_no_secret(combined, PASSWORD, ALT_PASSWORD)
    envelope = json.loads(dest.read_text("utf-8"))
    assert envelope["version"] == 2
    assert vault.unseal_payload_v2(envelope, ALT_PASSWORD) == expected
    assert not list(tmp_path.glob("*.tmp"))

    dest2 = tmp_path / "migrated_same_pass.sealed.json"
    fallback_pwd = write_password(tmp_path / "fallback.txt", test_password)
    _, out2, err2 = install_streams(monkeypatch)
    rc2 = cli.main(
        [
            "migrate-legacy",
            str(source),
            str(dest2),
            "--password-file",
            str(fallback_pwd),
        ]
    )
    assert rc2 == 0
    assert_no_secret(out2.getvalue() + err2.getvalue(), PASSWORD)
    envelope2 = json.loads(dest2.read_text("utf-8"))
    assert vault.unseal_payload_v2(envelope2, test_password) == expected


def test_recovery_split_fake_tty_prints_cards_and_non_tty_refuses(
    monkeypatch, session_state
):
    stdin, out, err = install_streams(
        monkeypatch, stdin_tty=True, stdout_tty=True
    )
    rc = cli.main(
        [
            "recovery",
            "split",
            "--vault",
            str(session_state.vault_path),
            "--password-file",
            str(session_state.pwd_file),
        ]
    )
    assert rc == 0
    text = out.getvalue()
    assert err.getvalue() == ""
    assert text.count("ONYX RECOVERY CARD") == 3
    assert text.count("RECOVERY MNEMONIC") == 3
    assert "Share index:       1 of 3" in text
    assert "Share index:       2 of 3" in text
    assert "Share index:       3 of 3" in text
    assert_no_secret(text, PASSWORD)

    _, out2, err2 = install_streams(monkeypatch)
    rc2 = cli.main(
        [
            "recovery",
            "split",
            "--vault",
            str(session_state.vault_path),
            "--password-file",
            str(session_state.pwd_file),
        ]
    )
    assert rc2 != 0
    assert out2.getvalue() == ""
    assert err2.getvalue().startswith("error: ")
    assert "ONYX RECOVERY CARD" not in err2.getvalue()
    assert "RECOVERY MNEMONIC" not in err2.getvalue()

    _, out3, err3 = install_streams(monkeypatch)
    rc3 = cli.main(
        [
            "recovery-split",
            "--vault",
            str(session_state.vault_path),
            "--password-file",
            str(session_state.pwd_file),
        ]
    )
    assert rc3 != 0
    assert out3.getvalue() == ""


def test_recovery_restore_two_shares_via_source_vault(
    monkeypatch, tmp_path, session_state, session_cards
):
    out_path = tmp_path / "restored2.sealed.json"
    ledger_path = tmp_path / "restored2.ledger.sqlite3"
    new_pwd = write_password(tmp_path / "new2.txt", ALT_PASSWORD)
    install_streams(monkeypatch, stdin_tty=True, stdout_tty=True)
    answers = iter([session_cards[0].mnemonic, session_cards[1].mnemonic, ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    rc = cli.main(
        [
            "recovery",
            "restore",
            str(out_path),
            "--new-password-file",
            str(new_pwd),
            "--source-vault",
            str(session_state.vault_path),
            "--ledger",
            str(ledger_path),
        ]
    )
    assert rc == 0
    captured = sys.stdout.getvalue() + sys.stderr.getvalue()
    assert_no_mnemonics(captured, [card.mnemonic for card in session_cards[:2]])
    assert_no_secret(captured, PASSWORD, ALT_PASSWORD)
    assert out_path.exists()
    assert ledger_path.exists()
    contents = vault.open_vault(out_path, ALT_PASSWORD)
    assert contents.sid == session_state.contents.sid
    assert contents.k_master == session_state.contents.k_master
    with Ledger(ledger_path) as ledger:
        seals = ledger.snapshot()["seals"]
    assert any(
        seal["seal_id"] == f"master:{contents.sid}"
        and seal["mode"] == "master"
        and set(seal["allowed_compartments"]) == set(COMPARTMENTS)
        for seal in seals
    )


def test_recovery_restore_three_shares_via_source_vault(
    monkeypatch, tmp_path, session_state, session_cards
):
    out_path = tmp_path / "restored3.sealed.json"
    ledger_path = tmp_path / "restored3.ledger.sqlite3"
    new_pwd = write_password(tmp_path / "new3.txt", ALT_PASSWORD_2)
    install_streams(monkeypatch, stdin_tty=True, stdout_tty=True)
    answers = iter(
        [
            session_cards[0].mnemonic,
            session_cards[1].mnemonic,
            session_cards[2].mnemonic,
        ]
    )
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    rc = cli.main(
        [
            "recovery-restore",
            str(out_path),
            "--new-password-file",
            str(new_pwd),
            "--source-vault",
            str(session_state.vault_path),
            "--ledger",
            str(ledger_path),
        ]
    )
    assert rc == 0
    captured = sys.stdout.getvalue() + sys.stderr.getvalue()
    assert_no_mnemonics(captured, [card.mnemonic for card in session_cards])
    assert_no_secret(captured, PASSWORD, ALT_PASSWORD_2)
    contents = vault.open_vault(out_path, ALT_PASSWORD_2)
    assert contents.sid == session_state.contents.sid
    assert contents.k_master == session_state.contents.k_master


def test_recovery_restore_non_tty_refuses_cleanly(
    monkeypatch, tmp_path, session_state
):
    out_path = tmp_path / "restored_nontty.sealed.json"
    new_pwd = write_password(tmp_path / "newnontty.txt", ALT_PASSWORD)
    _, out, err = install_streams(monkeypatch)
    rc = cli.main(
        [
            "recovery",
            "restore",
            str(out_path),
            "--new-password-file",
            str(new_pwd),
            "--source-vault",
            str(session_state.vault_path),
        ]
    )
    assert rc != 0
    assert out.getvalue() == ""
    assert err.getvalue().startswith("error: ")
    assert "Traceback" not in err.getvalue()
    assert not out_path.exists()