import asyncio
import base64
import io
import json
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import keyring
import pytest
from mcp import Client

from onyx import cli
from onyx.crypto import biscuit_policy, keytree, vault
from onyx.mcp_server import keyring_bridge as kb
from onyx.mcp_server import server as server_module
from onyx.state.ledger import Ledger, SealRevokedError
from onyx.state.turn_store import TurnStore

PASSWORD = "Test_NaVig@tor "
K_MASTER = bytes(range(32, 64))
SID = "sess-cli-phase2"
NOW = 1_800_000_000
MASTER_EXP = NOW + 10_000_000
MARKERS = {
    "meta_audit": "META_AUDIT_CLI_MARKER_111",
    "summary_public": "SUMMARY_PUBLIC_CLI_MARKER_222",
    "redacted_diff": "REDACTED_DIFF_CLI_MARKER_333",
    "full_reasoning": "FULL_REASONING_CLI_MARKER_444",
    "raw_pii_vault": "RAW_PII_VAULT_CLI_MARKER_555",
}
BISCUIT_FILE_KEYS = {
    "version",
    "mode",
    "seal_id",
    "session_id",
    "public_key_hex",
    "token_b64",
    "claims",
    "created_utc",
}
OFFLINE_FILE_KEYS = {
    "version",
    "mode",
    "seal_id",
    "session_id",
    "public_key_hex",
    "bundle",
    "claims",
    "created_utc",
}


class FakeTty(io.StringIO):
    def __init__(self, tty: bool = True, initial: str = ""):
        super().__init__(initial)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise keyring.errors.PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(kb.keyring, "set_password", fake.set_password)
    monkeypatch.setattr(kb.keyring, "get_password", fake.get_password)
    monkeypatch.setattr(kb.keyring, "delete_password", fake.delete_password)
    return fake


@pytest.fixture(scope="module")
def base_vault(tmp_path_factory):
    base = tmp_path_factory.mktemp("cli-phase2")
    path = base / "aegis_master.sealed.json"
    contents = vault.create_vault(path, PASSWORD, k_master=K_MASTER, sid=SID)
    return SimpleNamespace(base=base, path=path, contents=contents)


@pytest.fixture
def vault_copy(base_vault, tmp_path):
    target = tmp_path / "aegis_master.sealed.json"
    shutil.copy2(base_vault.path, target)
    return target


def install_streams(monkeypatch, *, stdin_tty=False, stdout_tty=False):
    stdin = FakeTty(stdin_tty)
    stdout = FakeTty(stdout_tty)
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    return stdin, stdout, stderr


def run_cli(monkeypatch, *argv, stdin_tty=False, stdout_tty=False):
    _, stdout, stderr = install_streams(
        monkeypatch, stdin_tty=stdin_tty, stdout_tty=stdout_tty
    )
    rc = cli.main(list(argv))
    return rc, stdout.getvalue(), stderr.getvalue()


def write_password(path: Path, value: str) -> Path:
    path.write_text(value + "\n", encoding="utf-8")
    return path


def assert_no_secrets(text: str, *extra: str) -> None:
    secrets_to_check = [
        PASSWORD,
        K_MASTER.hex(),
        base64.b64encode(K_MASTER).decode("ascii"),
        *extra,
    ]
    for secret in secrets_to_check:
        if secret:
            assert secret not in text


def patch_unlocked(monkeypatch, vault_path, *, sid=SID, expires=MASTER_EXP):
    master = kb.UnlockedMaster(
        k_master=K_MASTER,
        sid=sid,
        vault_path=str(Path(vault_path).resolve()),
        expires_utc=expires,
    )
    monkeypatch.setattr(
        kb,
        "load_unlocked_master",
        lambda vault_path, now_utc=None: master,
    )
    return master


def register_master(ledger_path, *, sid=SID, now_utc, max_turns=20):
    exp_utc = now_utc + 1_000_000
    with Ledger(ledger_path, now_utc=now_utc) as ledger:
        ledger.register_seal(
            f"master:{sid}",
            sid,
            "master",
            list(keytree.COMPARTMENTS),
            max_turns,
            exp_utc,
            created_utc=now_utc,
            now_utc=now_utc,
        )


def save_turn(turn_dir, turn_index):
    payload = f"+turn {turn_index} -> node phase2"
    compartments = {
        name: f"{marker} turn{turn_index}"
        for name, marker in MARKERS.items()
    }
    sealed = keytree.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=turn_index,
        symbolic_payload=payload,
        compartments=compartments,
    )
    TurnStore(turn_dir).save_turn(
        SID,
        turn_index,
        sym_sha256=sealed["sym_sha256"],
        compartments=sealed["compartments"],
        recorded_utc=NOW,
        overwrite=False,
    )


def render_with_server(
    monkeypatch,
    tmp_path,
    vault_path,
    ledger_path,
    turn_dir,
    subseal_path,
    turn_index=1,
):
    patch_unlocked(monkeypatch, vault_path)
    monkeypatch.setattr(server_module, "_now_utc", lambda: NOW)
    server = server_module.create_server(
        vault_path, ledger_path, turn_dir, tmp_path / "server_lenses"
    )

    async def _run():
        async with Client(server) as client:
            result = await client.call_tool(
                "codex_render_view",
                {
                    "session_id": SID,
                    "turn_index": turn_index,
                    "subseal_ref": str(subseal_path),
                },
            )
            assert result.is_error is False, result
            return json.loads(result.content[0].text)

    return asyncio.run(_run())


def minted_file(out_dir: Path) -> Path:
    files = sorted(out_dir.glob("*.json"))
    assert len(files) == 1, files
    return files[0]


def test_unlock_status_lock_flow_and_secret_hygiene(
    monkeypatch, tmp_path, vault_copy, fake_keyring, test_password
):
    assert test_password == PASSWORD
    pwd = write_password(tmp_path / "pw.txt", PASSWORD)
    rc, out, err = run_cli(
        monkeypatch,
        "unlock",
        "--vault",
        str(vault_copy),
        "--ttl",
        "30m",
        "--password-file",
        str(pwd),
    )
    assert rc == 0, err
    assert err == ""
    handle = fake_keyring.store[(kb.KEYRING_SERVICE, kb.KEYRING_USERNAME)]
    assert re.fullmatch(r"[0-9a-f]{64}", handle)
    cache_path = kb.unlock_cache_path(vault_copy)
    assert cache_path.exists()
    for expected in ("UNLOCKED", SID, str(cache_path), "Expires (UTC):"):
        assert expected in out
    assert_no_secrets(out + err, handle)

    rc, out, err = run_cli(monkeypatch, "status", "--vault", str(vault_copy))
    assert rc == 0
    assert err == ""
    assert "UNLOCKED" in out
    assert SID in out
    assert "Remaining seconds:" in out
    assert "Expires (UTC):" in out
    assert_no_secrets(out + err, handle)

    rc, jout, err = run_cli(
        monkeypatch, "status", "--vault", str(vault_copy), "--json"
    )
    assert rc == 0
    assert err == ""
    status = json.loads(jout)
    assert status["state"] == "UNLOCKED"
    assert status["sid"] == SID
    assert status["remaining_seconds"] > 0
    assert_no_secrets(jout, handle)

    rc, out, err = run_cli(monkeypatch, "lock", "--vault", str(vault_copy))
    assert rc == 0
    assert err == ""
    assert "LOCKED_OUT_OF_BAND" in out
    assert not cache_path.exists()
    assert (kb.KEYRING_SERVICE, kb.KEYRING_USERNAME) not in fake_keyring.store
    assert_no_secrets(out + err, handle)

    rc, out, err = run_cli(monkeypatch, "status", "--vault", str(vault_copy))
    assert rc == 0
    assert "LOCKED_OUT_OF_BAND" in out
    assert "onyx unlock" in out
    assert "Credentials:" in out
    assert_no_secrets(out + err)


def test_unlock_invalid_ttl_and_non_tty_missing_password_fail_cleanly(
    monkeypatch, tmp_path, vault_copy, test_password
):
    assert test_password == PASSWORD
    pwd = write_password(tmp_path / "pw.txt", PASSWORD)
    cache_path = kb.unlock_cache_path(vault_copy)
    for ttl in ("bogus", "0s", "1800", "99h"):
        rc, out, err = run_cli(
            monkeypatch,
            "unlock",
            "--vault",
            str(vault_copy),
            "--ttl",
            ttl,
            "--password-file",
            str(pwd),
        )
        assert rc != 0
        assert out == ""
        assert err.startswith("error: ")
        assert "Traceback" not in err
        assert not cache_path.exists()
        assert_no_secrets(out + err)

    rc, out, err = run_cli(
        monkeypatch, "unlock", "--vault", str(vault_copy)
    )
    assert rc != 0
    assert out == ""
    assert err.startswith("error: ")
    assert "password file" in err.lower() or "tty" in err.lower()
    assert "Traceback" not in err
    assert not cache_path.exists()
    assert_no_secrets(out + err)


def test_lens_preview_biscuit_offline_and_json(
    monkeypatch, tmp_path, vault_copy
):
    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "preview",
        "--vault",
        str(vault_copy),
        "--compartments",
        "meta_audit,summary_public",
        "--ttl-minutes",
        "60",
        "--max-turns",
        "3",
    )
    assert rc == 0
    assert err == ""
    lowered = out.lower()
    assert SID in out
    assert "meta_audit" in out and "summary_public" in out
    assert "withheld" in lowered
    for comp in ("redacted_diff", "full_reasoning", "raw_pii_vault"):
        assert comp in out
    assert "biscuit" in lowered
    assert "gatekeeper-enforced" in lowered
    assert "advisory only" not in lowered
    assert "Estimated expiry (UTC):" in out
    assert "Max turns: 3" in out
    assert_no_secrets(out + err)

    rc, jout, err = run_cli(
        monkeypatch,
        "lens",
        "preview",
        "--vault",
        str(vault_copy),
        "--compartments",
        "meta_audit,summary_public",
        "--ttl-minutes",
        "60",
        "--max-turns",
        "3",
        "--json",
    )
    assert rc == 0
    assert err == ""
    report = json.loads(jout)
    assert report["session_id"] == SID
    assert report["compartments"] == ["meta_audit", "summary_public"]
    assert report["withheld"] == [
        "redacted_diff",
        "full_reasoning",
        "raw_pii_vault",
    ]
    assert report["mode"] == "biscuit"
    assert report["max_turns"] == 3
    assert report["ttl_minutes"] == 60
    assert report["expiry_enforcement"] == "gatekeeper-enforced"
    assert report["turn_cap_enforcement"] == "gatekeeper-enforced"
    assert "no raw" in report["key_semantics"].lower() or "no raw" in report["enforcement"].lower()
    assert_no_secrets(jout)

    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "preview",
        "--vault",
        str(vault_copy),
        "--compartments",
        "summary_public,redacted_diff",
        "--ttl-minutes",
        "30",
        "--max-turns",
        "2",
        "--mode",
        "offline_bundle",
    )
    assert rc == 0
    assert err == ""
    lowered = out.lower()
    assert "offline" in lowered
    assert "advisory only" in lowered
    assert "no online revocation" in lowered or "cannot be revoked online" in lowered
    assert "Warnings:" in out
    assert "withheld" in lowered
    assert "full_reasoning" in out and "raw_pii_vault" in out
    assert_no_secrets(out + err)


def test_lens_preview_rejects_invalid_inputs_and_offline_sensitive(
    monkeypatch, tmp_path, vault_copy
):
    base = [
        "lens",
        "preview",
        "--vault",
        str(vault_copy),
        "--ttl-minutes",
        "30",
        "--max-turns",
        "2",
    ]
    for comp in ("full_reasoning", "raw_pii_vault"):
        rc, out, err = run_cli(
            monkeypatch,
            *base,
            "--compartments",
            comp,
            "--mode",
            "offline_bundle",
        )
        assert rc != 0
        assert out == ""
        assert "sensitive" in err.lower() and "forbidden" in err.lower()
        assert "Traceback" not in err
        assert_no_secrets(out + err)

    cases = [
        ("--compartments", "bogus"),
        ("--compartments", "summary_public,summary_public"),
        ("--compartments", ""),
        ("--compartments", "summary_public", "--ttl-minutes", "0"),
        ("--compartments", "summary_public", "--max-turns", "0"),
        ("--compartments", "summary_public", "--mode", "other"),
    ]
    for overrides in cases:
        args = list(base)
        idx = 0
        while idx < len(overrides):
            key = overrides[idx]
            value = overrides[idx + 1]
            if key in args:
                args[args.index(key) + 1] = value
            else:
                args.extend([key, value])
            idx += 2
        rc, out, err = run_cli(monkeypatch, *args)
        assert rc != 0, (overrides, out, err)
        assert out == ""
        assert err.startswith("error: ")
        assert "Traceback" not in err
        assert_no_secrets(out + err)

    missing_vault = tmp_path / "missing.json"
    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "preview",
        "--vault",
        str(missing_vault),
        "--compartments",
        "summary_public",
        "--ttl-minutes",
        "30",
        "--max-turns",
        "2",
    )
    assert rc != 0
    assert out == ""
    assert err.startswith("error: ")
    assert "Traceback" not in err


def test_lens_mint_biscuit_file_ledger_receipt_and_server_roundtrip(
    monkeypatch, tmp_path, vault_copy, test_password
):
    assert test_password == PASSWORD
    monkeypatch.setattr(cli, "time", SimpleNamespace(time=lambda: NOW))
    pwd = write_password(tmp_path / "pw.txt", PASSWORD)
    out_dir = tmp_path / "lenses"
    ledger_path = tmp_path / "ledger.sqlite3"
    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "mint",
        "--vault",
        str(vault_copy),
        "--compartments",
        "summary_public,redacted_diff",
        "--ttl-minutes",
        "60",
        "--max-turns",
        "3",
        "--out-dir",
        str(out_dir),
        "--ledger",
        str(ledger_path),
        "--password-file",
        str(pwd),
    )
    assert rc == 0, err
    assert err == ""
    assert "Lens minted" in out
    assert "Mode: biscuit" in out
    assert "Max turns: 3" in out
    assert SID in out
    assert "token_b64" not in out
    assert "bundle" not in out
    path = minted_file(out_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == BISCUIT_FILE_KEYS
    assert data["version"] == 1
    assert data["mode"] == "biscuit"
    assert data["seal_id"]
    assert data["session_id"] == SID
    assert re.fullmatch(r"[0-9a-f]{64}", data["public_key_hex"])
    assert isinstance(data["token_b64"], str) and data["token_b64"]
    assert data["claims"] == {
        "session_id": SID,
        "allowed_compartments": ["summary_public", "redacted_diff"],
        "exp_utc": NOW + 3600,
        "max_turns": 3,
        "jti": data["seal_id"],
    }
    assert data["created_utc"] == NOW
    seal_id = data["seal_id"]
    assert str(path) in out
    assert seal_id in out
    assert data["token_b64"] not in out
    assert data["public_key_hex"] not in out
    assert_no_secrets(out + err, data["token_b64"], data["public_key_hex"])

    with Ledger(ledger_path, now_utc=NOW) as ledger:
        row = ledger.get_seal(seal_id)
    assert row["mode"] == "biscuit"
    assert row["session_id"] == SID
    assert set(row["allowed_compartments"]) == {
        "summary_public",
        "redacted_diff",
    }
    assert row["max_turns"] == 3
    assert row["exp_utc"] == NOW + 3600
    assert row["created_utc"] == NOW
    assert row["turns_used"] == 0

    turn_dir = tmp_path / "turns"
    save_turn(turn_dir, 1)
    rendered = render_with_server(
        monkeypatch,
        tmp_path,
        vault_copy,
        ledger_path,
        turn_dir,
        path,
        1,
    )
    assert rendered["status"] == "OK"
    assert rendered["seal_id"] == seal_id
    assert set(rendered["compartments"]) == {
        "summary_public",
        "redacted_diff",
    }
    assert MARKERS["summary_public"] in rendered["compartments"]["summary_public"]
    assert MARKERS["redacted_diff"] in rendered["compartments"]["redacted_diff"]
    rendered_dump = json.dumps(rendered)
    assert MARKERS["full_reasoning"] not in rendered_dump
    assert MARKERS["raw_pii_vault"] not in rendered_dump
    assert data["token_b64"] not in rendered_dump
    assert_no_secrets(rendered_dump, data["token_b64"])


def test_lens_mint_offline_bundle_file_ledger_render_and_sensitive_reject(
    monkeypatch, tmp_path, vault_copy
):
    patch_unlocked(monkeypatch, vault_copy)
    monkeypatch.setattr(cli, "time", SimpleNamespace(time=lambda: NOW))
    out_dir = tmp_path / "offline_lenses"
    ledger_path = tmp_path / "offline.ledger.sqlite3"
    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "mint",
        "--vault",
        str(vault_copy),
        "--compartments",
        "meta_audit,summary_public",
        "--ttl-minutes",
        "30",
        "--max-turns",
        "2",
        "--mode",
        "offline_bundle",
        "--out-dir",
        str(out_dir),
        "--ledger",
        str(ledger_path),
    )
    assert rc == 0, err
    assert err == ""
    assert "Mode: offline_bundle" in out
    assert "token_b64" not in out
    assert "\"bundle\"" not in out
    assert_no_secrets(out + err)
    path = minted_file(out_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == OFFLINE_FILE_KEYS
    assert data["version"] == 1
    assert data["mode"] == "offline_bundle"
    assert re.fullmatch(r"offline:[0-9a-f]{16}", data["seal_id"])
    assert data["seal_id"].startswith("offline:")
    assert data["session_id"] == SID
    assert re.fullmatch(r"[0-9a-f]{64}", data["public_key_hex"])
    assert isinstance(data["bundle"], dict)
    assert data["claims"] == {
        "session_id": SID,
        "allowed_compartments": ["meta_audit", "summary_public"],
        "turns": [1, 2],
        "exp_utc": NOW + 1800,
        "max_turns": 2,
        "jti": data["seal_id"],
        "seal_id": data["seal_id"],
    }
    assert data["created_utc"] == NOW
    verified = biscuit_policy.verify_offline_bundle(
        data["bundle"], public_key_hex=data["public_key_hex"]
    )
    assert verified.session_id == SID
    assert verified.allowed_compartments == ("meta_audit", "summary_public")
    assert verified.turns == (1, 2)
    seal_id = data["seal_id"]
    assert str(path) in out and seal_id in out
    assert json.dumps(data["bundle"]) not in out

    with Ledger(ledger_path, now_utc=NOW) as ledger:
        row = ledger.get_seal(seal_id)
    assert row["mode"] == "offline_bundle"
    assert row["session_id"] == SID
    assert set(row["allowed_compartments"]) == {"meta_audit", "summary_public"}
    assert row["max_turns"] == 2
    assert row["exp_utc"] == NOW + 1800
    assert row["created_utc"] == NOW

    turn_dir = tmp_path / "turns"
    save_turn(turn_dir, 1)
    save_turn(turn_dir, 2)
    rendered = render_with_server(
        monkeypatch,
        tmp_path,
        vault_copy,
        ledger_path,
        turn_dir,
        path,
        1,
    )
    assert rendered["status"] == "OK"
    assert rendered["seal_id"] == seal_id
    assert set(rendered["compartments"]) == {"meta_audit", "summary_public"}
    assert MARKERS["meta_audit"] in rendered["compartments"]["meta_audit"]
    assert MARKERS["summary_public"] in rendered["compartments"]["summary_public"]
    assert_no_secrets(json.dumps(rendered))

    before_files = set(out_dir.glob("*.json"))
    for comp in ("full_reasoning", "raw_pii_vault"):
        rc, out2, err2 = run_cli(
            monkeypatch,
            "lens",
            "mint",
            "--vault",
            str(vault_copy),
            "--compartments",
            comp,
            "--ttl-minutes",
            "30",
            "--max-turns",
            "2",
            "--mode",
            "offline_bundle",
            "--out-dir",
            str(tmp_path / "rejected_lenses"),
            "--ledger",
            str(tmp_path / "rejected.ledger.sqlite3"),
        )
        assert rc != 0
        assert out2 == ""
        assert "sensitive" in err2.lower() and "forbidden" in err2.lower()
        assert "Traceback" not in err2
        assert_no_secrets(out2 + err2)
    assert set(out_dir.glob("*.json")) == before_files
    assert not (tmp_path / "rejected_lenses").exists()
    assert not (tmp_path / "rejected.ledger.sqlite3").exists()


def test_revoke_changes_ledger_blocks_server_and_unknown_error(
    monkeypatch, tmp_path, vault_copy
):
    patch_unlocked(monkeypatch, vault_copy)
    monkeypatch.setattr(cli, "time", SimpleNamespace(time=lambda: NOW))
    out_dir = tmp_path / "lenses"
    ledger_path = tmp_path / "revoke.ledger.sqlite3"
    rc, out, err = run_cli(
        monkeypatch,
        "lens",
        "mint",
        "--vault",
        str(vault_copy),
        "--compartments",
        "summary_public",
        "--ttl-minutes",
        "60",
        "--max-turns",
        "3",
        "--out-dir",
        str(out_dir),
        "--ledger",
        str(ledger_path),
    )
    assert rc == 0, err
    path = minted_file(out_dir)
    data = json.loads(path.read_text(encoding="utf-8"))
    seal_id = data["seal_id"]
    turn_dir = tmp_path / "turns"
    save_turn(turn_dir, 1)

    rc, out, err = run_cli(
        monkeypatch,
        "revoke",
        seal_id,
        "--ledger",
        str(ledger_path),
        "--reason",
        "test revoke",
    )
    assert rc == 0, err
    assert err == ""
    assert seal_id in out
    assert "revoked" in out.lower()
    assert "test revoke" in out
    assert_no_secrets(out + err)

    with Ledger(ledger_path, now_utc=NOW) as ledger:
        assert ledger.is_revoked(seal_id) is True
        with pytest.raises(SealRevokedError):
            ledger.authorize_turn(
                seal_id,
                turn_index=1,
                requested_compartments=["summary_public"],
                now_utc=NOW,
            )

    rendered = render_with_server(
        monkeypatch,
        tmp_path,
        vault_copy,
        ledger_path,
        turn_dir,
        path,
        1,
    )
    assert rendered.get("error") == "SEAL_REVOKED"
    assert_no_secrets(json.dumps(rendered))

    rc, out, err = run_cli(
        monkeypatch,
        "revoke",
        "unknown-seal-id",
        "--ledger",
        str(ledger_path),
    )
    assert rc != 0
    assert out == ""
    assert err.startswith("error: ")
    assert "not found" in err.lower()
    assert "Traceback" not in err
    assert_no_secrets(out + err)


def test_mcp_install_clients_dry_run_and_registration_commands(
    monkeypatch, tmp_path
):
    vault_path = tmp_path / "aegis_master.sealed.json"
    ledger_path = tmp_path / "custom.ledger.sqlite3"
    for client, top_key in (
        ("kilo", "mcp"),
        ("claude", "mcpServers"),
        ("antigravity", "mcpServers"),
    ):
        target = tmp_path / f"{client}.json"
        rc, out, err = run_cli(
            monkeypatch,
            "mcp-install",
            "--client",
            client,
            "--target",
            str(target),
            "--vault",
            str(vault_path),
            "--ledger",
            str(ledger_path),
        )
        assert rc == 0, err
        assert err == ""
        assert str(target) in out
        assert "Onyx MCP config" in out
        assert_no_secrets(out + err)
        data = json.loads(target.read_text(encoding="utf-8"))
        assert set(data) == {top_key}
        entry = data[top_key]["onyx"]
        if client == "kilo":
            assert entry["type"] == "local"
            assert isinstance(entry["command"], list)
            assert entry["timeout"] == 30000
            env = entry["environment"]
            assert "Registration command:" not in out
        else:
            assert isinstance(entry["command"], str)
            assert isinstance(entry["args"], list)
            env = entry["env"]
            if client == "claude":
                assert "claude mcp add --transport stdio" in out
                assert "onyx.mcp_server.server" in out
            else:
                assert "agy mcp add" in out
                assert "onyx.mcp_server.server" in out
        assert env == {
            "ONYX_VAULT": str(vault_path.resolve()),
            "ONYX_LEDGER": str(ledger_path.resolve()),
        }
        assert Path(env["ONYX_VAULT"]).is_absolute()
        assert Path(env["ONYX_LEDGER"]).is_absolute()

    dry_target = tmp_path / "dry_run.json"
    rc, out, err = run_cli(
        monkeypatch,
        "mcp-install",
        "--client",
        "kilo",
        "--target",
        str(dry_target),
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--dry-run",
    )
    assert rc == 0
    assert err == ""
    assert not dry_target.exists()
    assert "dry-run" in out.lower()

    existing = tmp_path / "existing.json"
    original = json.dumps({"keep": True}) + "\n"
    existing.write_text(original, encoding="utf-8")
    rc, out, err = run_cli(
        monkeypatch,
        "mcp-install",
        "--client",
        "antigravity",
        "--target",
        str(existing),
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--dry-run",
    )
    assert rc == 0
    assert existing.read_text(encoding="utf-8") == original
    assert json.loads(existing.read_text(encoding="utf-8")) == {"keep": True}
    assert "would update" in out.lower()

    rc, out, err = run_cli(
        monkeypatch,
        "mcp-install",
        "--client",
        "bogus",
        "--target",
        str(tmp_path / "bogus.json"),
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
    )
    assert rc != 0
    assert out == ""
    assert err.startswith("error: ")
    assert not (tmp_path / "bogus.json").exists()


def make_doctor_env(tmp_path, base_vault):
    vault_path = tmp_path / "aegis_master.sealed.json"
    shutil.copy2(base_vault.path, vault_path)
    ledger_path = Path(str(vault_path) + ".ledger.sqlite3")
    now = int(time.time())
    register_master(ledger_path, now_utc=now)
    return vault_path, ledger_path


def test_doctor_valid_vault_and_ledger_passes_json_and_text(
    monkeypatch, tmp_path, base_vault, test_password
):
    assert test_password == PASSWORD
    monkeypatch.chdir(tmp_path)
    vault_path, ledger_path = make_doctor_env(tmp_path, base_vault)
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc == 0, out + err
    assert err == ""
    report = json.loads(out)
    assert report["ok"] is True
    checks = {check["name"]: check for check in report["checks"]}
    for name in (
        "vault_exists",
        "vault_format",
        "vault_kdf",
        "ledger_exists",
        "ledger_integrity",
        "ledger_foreign_keys",
        "ledger_pragmas",
        "ledger_schema",
        "ledger_clock",
        "ledger_seals",
        "legacy_plaintext",
        "temp_files",
    ):
        assert name in checks, name
        assert checks[name]["status"] != "fail", checks[name]
    for name in (
        "vault_format",
        "vault_kdf",
        "ledger_integrity",
        "ledger_pragmas",
        "ledger_clock",
        "legacy_plaintext",
        "temp_files",
    ):
        assert checks[name]["status"] == "ok", checks[name]
    assert report["summary"]["fail"] == 0
    assert_no_secrets(out + err)

    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
    )
    assert rc == 0
    assert err == ""
    assert "[OK]" in out
    assert "Summary:" in out
    assert_no_secrets(out + err)


def test_doctor_failures_missing_corrupt_and_legacy_plaintext(
    monkeypatch, tmp_path, base_vault
):
    monkeypatch.chdir(tmp_path)
    vault_path, ledger_path = make_doctor_env(tmp_path, base_vault)

    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(tmp_path / "missing.json"),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    assert err == ""
    report = json.loads(out)
    assert report["ok"] is False
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["vault_exists"]["status"] == "fail"
    assert_no_secrets(out + err)

    corrupt_vault = tmp_path / "corrupt.json"
    corrupt_vault.write_text("{}", encoding="utf-8")
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(corrupt_vault),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["vault_format"]["status"] == "fail"

    legacy_vault = tmp_path / "legacy.json"
    legacy_vault.write_text(
        json.dumps(
            {
                "version": 1,
                "type": "dual-key-sealed-capability",
                "seal": "scrypt-aes256gcm-v1",
            }
        ),
        encoding="utf-8",
    )
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(legacy_vault),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["vault_format"]["status"] == "fail"

    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(tmp_path / "missing.sqlite3"),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["ledger_exists"]["status"] == "fail"

    corrupt_ledger = tmp_path / "corrupt.sqlite3"
    corrupt_ledger.write_text("not a sqlite database", encoding="utf-8")
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(corrupt_ledger),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    assert report["ok"] is False

    attachments = tmp_path / "attachments"
    attachments.mkdir()
    (attachments / "attachment_a.md").write_text(
        "PLAINTEXT_SENTINEL_SHOULD_NOT_APPEAR", encoding="utf-8"
    )
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["legacy_plaintext"]["status"] == "fail"
    assert "PLAINTEXT_SENTINEL_SHOULD_NOT_APPEAR" not in out + err
    assert_no_secrets(out + err)


def test_doctor_detects_temp_files_pragma_tamper_and_future_clock(
    monkeypatch, tmp_path, base_vault
):
    monkeypatch.chdir(tmp_path)
    vault_path, ledger_path = make_doctor_env(tmp_path, base_vault)
    tmp_file = vault_path.parent / "leftover.tmp"
    tmp_file.write_text("leftover", encoding="utf-8")
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["temp_files"]["status"] == "fail"
    assert "leftover.tmp" in out
    tmp_file.unlink()

    conn = sqlite3.connect(str(ledger_path))
    try:
        value = conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
    finally:
        conn.close()
    assert str(value).lower() == "delete"
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(ledger_path),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["ledger_pragmas"]["status"] == "fail"
    assert "journal_mode=delete" in checks["ledger_pragmas"]["message"]

    future_ledger = tmp_path / "future.sqlite3"
    future_now = int(time.time()) + 5000
    register_master(future_ledger, now_utc=future_now)
    rc, out, err = run_cli(
        monkeypatch,
        "doctor",
        "--vault",
        str(vault_path),
        "--ledger",
        str(future_ledger),
        "--json",
    )
    assert rc != 0
    report = json.loads(out)
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["ledger_clock"]["status"] == "fail"
    assert_no_secrets(out + err)
