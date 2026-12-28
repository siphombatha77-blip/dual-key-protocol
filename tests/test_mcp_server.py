import asyncio
import base64
import hashlib
import json
import logging
import os
import shutil
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import Client

from onyx.codex import anti_leak
from onyx.crypto import biscuit_policy, keytree, vault
from onyx.mcp_server import keyring_bridge as kb
from onyx.mcp_server import server as server_module
from onyx.state.ledger import Ledger
from onyx.state.turn_store import TurnStore

PASS = "Test_NaVig@tor "
SID = "sess-phase2-1"
K_MASTER = bytes(range(32, 64))
NOW = 1_800_000_000
MASTER_EXP = NOW + 10_000_000
UNLOCK_TTL = 1800
EXPECTED_TOOLS = [
    "codex_status",
    "codex_seal_turn",
    "codex_render_view",
    "codex_mint_subseal",
    "codex_revoke_seal",
]
MARKERS = {
    "meta_audit": "META_AUDIT_UNIQUE_MARKER_111",
    "summary_public": "SUMMARY_PUBLIC_UNIQUE_MARKER_222",
    "redacted_diff": "REDACTED_DIFF_UNIQUE_MARKER_333",
    "full_reasoning": "FULL_REASONING_UNIQUE_MARKER_444",
    "raw_pii_vault": "RAW_PII_VAULT_UNIQUE_MARKER_555",
}
SENSITIVE_MARKERS = (
    MARKERS["full_reasoning"],
    MARKERS["raw_pii_vault"],
)


@pytest.fixture(scope="module")
def vault_file(tmp_path_factory):
    base = tmp_path_factory.mktemp("mcp-vault")
    path = base / "aegis_master.sealed.json"
    contents = vault.create_vault(
        path, PASS, k_master=K_MASTER, sid=SID
    )
    assert contents.sid == SID
    assert contents.k_master == K_MASTER
    return path


@pytest.fixture
def env(tmp_path, vault_file, monkeypatch):
    vault_path = tmp_path / "aegis_master.sealed.json"
    shutil.copy2(vault_file, vault_path)
    monkeypatch.setattr(server_module, "_now_utc", lambda: NOW)
    return SimpleNamespace(
        base=tmp_path,
        vault=vault_path,
        ledger=tmp_path / "ledger.sqlite3",
        turn_dir=tmp_path / "turns",
        subseal_dir=tmp_path / "lenses",
    )


def install_unlock(
    monkeypatch,
    vault_path,
    *,
    unlocked=True,
    sid=SID,
    expires=MASTER_EXP,
):
    master = None
    if unlocked:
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


def register_master(
    ledger_path,
    *,
    sid=SID,
    max_turns=20,
    exp_utc=MASTER_EXP,
    allowed=None,
):
    with Ledger(ledger_path, now_utc=NOW) as ledger:
        return ledger.register_seal(
            f"master:{sid}",
            sid,
            "master",
            list(keytree.COMPARTMENTS) if allowed is None else allowed,
            max_turns,
            exp_utc,
            created_utc=NOW,
            now_utc=NOW,
        )


def make_server(
    env,
    monkeypatch,
    *,
    register=True,
    unlocked=True,
    expires=MASTER_EXP,
    master_kwargs=None,
):
    if register:
        register_master(env.ledger, **(master_kwargs or {}))
    install_unlock(
        monkeypatch,
        env.vault,
        unlocked=unlocked,
        expires=expires,
    )
    return server_module.create_server(
        env.vault, env.ledger, env.turn_dir, env.subseal_dir
    )


def run_tools(server, calls):
    async def _run():
        results = []
        async with Client(server) as client:
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                assert result.is_error is False, result
                results.append(json.loads(result.content[0].text))
        return results

    return asyncio.run(_run())


def call_tool(server, name, **arguments):
    return run_tools(server, [(name, arguments)])[0]


async def list_tools_async(server):
    async with Client(server) as client:
        return await client.list_tools()


def seal_payload(suffix="1"):
    return f"+turn {suffix} -> node phase2"


def seal_compartments(suffix="1"):
    return {
        name: f"{marker} turn{suffix}"
        for name, marker in MARKERS.items()
    }


def seal_turn(server, suffix="1"):
    result = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload(suffix),
        compartments=seal_compartments(suffix),
    )
    assert result.get("status") == "OK", result
    return result


def assert_no_markers(text, markers=MARKERS.values()):
    for marker in markers:
        assert marker not in text


def test_tool_registration_schema_and_locked_status(env, monkeypatch, capsys):
    server = make_server(env, monkeypatch, register=False, unlocked=False)
    tools_result = asyncio.run(list_tools_async(server))
    tools = tools_result.tools
    assert [tool.name for tool in tools] == EXPECTED_TOOLS
    assert len(tools) == 5
    forbidden = {"password", "passphrase", "key", "secret", "k_master"}
    for tool in tools:
        assert isinstance(tool.description, str) and tool.description
        schema = tool.input_schema or {}
        properties = schema.get("properties", {})
        for name in properties:
            lowered = name.lower()
            assert lowered not in forbidden
            assert "password" not in lowered
            assert "passphrase" not in lowered
            assert "secret" not in lowered
        assert schema.get("type") == "object"

    status = call_tool(server, "codex_status")
    assert status["state"] == "LOCKED_OUT_OF_BAND"
    assert status["remaining_seconds"] is None
    assert status["session_id"] is None
    assert status["protocol_version"] == "1.0"
    assert status["compartments"] == list(keytree.COMPARTMENTS)
    assert "onyx unlock" in status["message"]
    assert Path(status["vault"]).is_absolute()

    captured = capsys.readouterr()
    assert captured.out == ""

    handlers = server_module.LOGGER.handlers
    assert handlers
    for handler in handlers:
        assert isinstance(handler, logging.StreamHandler)
        assert handler.stream is sys.stderr
        assert any(
            isinstance(item, server_module.SecretScrubbingFilter)
            for item in handler.filters
        )
        assert isinstance(handler.formatter, server_module.SecretScrubbingFormatter)

    source = Path(server_module.__file__).read_text(encoding="utf-8")
    assert "print(" not in source
    assert "sys.stdout" not in source
    assert "recovery" not in source.lower()


def test_locked_tools_and_revoke_while_locked(env, monkeypatch):
    with Ledger(env.ledger, now_utc=NOW) as ledger:
        ledger.register_seal(
            "target-seal",
            SID,
            "biscuit",
            ["summary_public"],
            1,
            MASTER_EXP,
            created_utc=NOW,
            now_utc=NOW,
        )
    server = make_server(env, monkeypatch, register=False, unlocked=False)
    locked_message = (
        "Run 'onyx unlock --ttl 30m' in a local terminal. "
        "Passphrases are never accepted in chat."
    )
    calls = [
        (
            "codex_seal_turn",
            {
                "session_id": SID,
                "symbolic_payload": seal_payload(),
                "compartments": seal_compartments(),
            },
        ),
        ("codex_render_view", {"session_id": SID, "turn_index": 1}),
        (
            "codex_mint_subseal",
            {
                "session_id": SID,
                "compartments": ["summary_public"],
                "ttl_minutes": 60,
                "max_turns": 3,
            },
        ),
    ]
    results = run_tools(server, calls)
    for result in results:
        assert result["status"] == "LOCKED_OUT_OF_BAND"
        assert result["error"] == "LOCKED_OUT_OF_BAND"
        assert result["message"] == locked_message
        assert "k_master" not in result
        assert K_MASTER.hex() not in json.dumps(result)

    revoke = call_tool(server, "codex_revoke_seal", seal_id="target-seal", reason="test")
    assert revoke["status"] == "OK"
    assert revoke["seal_id"] == "target-seal"
    assert revoke["revoked"] is True
    assert revoke["revoked_utc"] == NOW
    with Ledger(env.ledger, now_utc=NOW) as ledger:
        snapshot = ledger.snapshot()
    assert any(
        row["seal_id"] == "target-seal" for row in snapshot["revoked_seals"]
    )

    missing = call_tool(server, "codex_revoke_seal", seal_id="missing-seal")
    assert missing["error"] == "SEAL_NOT_FOUND"
    assert "status" not in missing
    invalid = call_tool(server, "codex_revoke_seal", seal_id="")
    assert invalid["error"] == "INVALID_SEAL_ID"


def test_master_seal_must_be_registered(env, monkeypatch):
    server = make_server(env, monkeypatch, register=False, unlocked=True)
    result = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload(),
        compartments=seal_compartments(),
    )
    assert result["error"] == "MASTER_SEAL_NOT_REGISTERED"
    assert "status" not in result


def test_end_to_end_master_seal_render_and_replay(env, monkeypatch, capsys):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    status = call_tool(server, "codex_status")
    assert status["state"] == "UNLOCKED"
    assert status["session_id"] == SID
    assert status["remaining_seconds"] == MASTER_EXP - NOW
    assert status["protocol_version"] == "1.0"
    assert status["compartments"] == list(keytree.COMPARTMENTS)
    assert K_MASTER.hex() not in json.dumps(status)

    payload = seal_payload("1")
    result = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=payload,
        compartments=seal_compartments("1"),
    )
    assert result["status"] == "OK"
    assert result["session_id"] == SID
    assert result["turn_index"] == 1
    assert result["sym_sha256"] == hashlib.sha256(payload.encode("utf-8")).hexdigest()
    assert result["compartments"] == sorted(keytree.COMPARTMENTS)
    assert result["recorded_utc"] == NOW
    assert set(result["compartment_digests"]) == set(keytree.COMPARTMENTS)
    stored = TurnStore(env.turn_dir).load_turn(SID, 1)
    for comp, digest in result["compartment_digests"].items():
        ct_b64 = stored["compartments"][comp]["ct"]
        assert digest == hashlib.sha256(ct_b64.encode("ascii")).hexdigest()
    dumped = json.dumps(result)
    assert_no_markers(dumped)
    assert K_MASTER.hex() not in dumped
    assert PASS not in dumped

    rendered = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=1
    )
    assert rendered["status"] == "OK"
    assert rendered["session_id"] == SID
    assert rendered["turn_index"] == 1
    assert rendered["seal_id"] == f"master:{SID}"
    assert rendered["sym_sha256"] == result["sym_sha256"]
    assert rendered["rendered_utc"] == NOW
    assert set(rendered["compartments"]) == {
        "meta_audit",
        "summary_public",
        "redacted_diff",
    }
    for comp, wrapped in rendered["compartments"].items():
        assert wrapped.startswith(anti_leak.DATA_OPEN + "\n")
        assert wrapped.endswith("\n" + anti_leak.DATA_CLOSE)
        assert MARKERS[comp] in wrapped
    rendered_dump = json.dumps(rendered)
    assert "raw_pii_vault" not in rendered_dump
    assert "full_reasoning" not in rendered_dump
    assert_no_markers(rendered_dump, SENSITIVE_MARKERS)
    assert K_MASTER.hex() not in rendered_dump

    replay = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=1
    )
    assert replay["error"] == "TURN_REPLAY"
    assert "status" not in replay

    result2 = seal_turn(server, "2")
    assert result2["turn_index"] == 2
    rendered2 = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=2
    )
    assert rendered2["status"] == "OK"
    assert rendered2["turn_index"] == 2
    assert set(rendered2["compartments"]) == {
        "meta_audit",
        "summary_public",
        "redacted_diff",
    }
    assert "turn2" in rendered2["compartments"]["summary_public"]
    replay2 = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=2
    )
    assert replay2["error"] == "TURN_REPLAY"

    invalid_index = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=0
    )
    assert invalid_index["error"] == "INVALID_TURN_INDEX"
    missing_turn = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=99
    )
    assert missing_turn["error"] == "TURN_NOT_FOUND"
    wrong_session = call_tool(
        server,
        "codex_render_view",
        session_id="other-session",
        turn_index=1,
    )
    assert wrong_session["error"] == "SESSION_MISMATCH"

    bad_payload = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload="\U0001F600",
        compartments=seal_compartments("x"),
    )
    assert bad_payload["error"] == "SYMBOLIC_PAYLOAD_INVALID"
    empty_payload = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload="",
        compartments=seal_compartments("x"),
    )
    assert empty_payload["error"] == "SYMBOLIC_PAYLOAD_INVALID"
    bad_compartments = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload("x"),
        compartments={},
    )
    assert bad_compartments["error"] == "INVALID_COMPARTMENTS"
    unknown_compartment = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload("x"),
        compartments={"bogus": "value"},
    )
    assert unknown_compartment["error"] == "INVALID_COMPARTMENTS"
    assert TurnStore(env.turn_dir).list_turns(SID) == [1, 2]
    assert capsys.readouterr().out == ""


def test_biscuit_subseal_mint_render_and_revoke(env, monkeypatch):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    for suffix in ("1", "2", "3"):
        result = seal_turn(server, suffix)
        assert result["turn_index"] == int(suffix)

    receipt = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public", "redacted_diff"],
        ttl_minutes=60,
        max_turns=3,
        mode="biscuit",
    )
    assert receipt["status"] == "OK"
    assert receipt["mode"] == "biscuit"
    assert receipt["session_id"] == SID
    assert receipt["allowed_compartments"] == ["summary_public", "redacted_diff"]
    assert receipt["exp_utc"] == NOW + 3600
    assert receipt["max_turns"] == 3
    assert receipt["ttl_minutes"] == 60
    assert receipt["created_utc"] == NOW
    seal_id = receipt["seal_id"]
    path = Path(receipt["path"])
    assert path.is_absolute()
    assert path.is_file()
    receipt_dump = json.dumps(receipt)
    assert "token_b64" not in receipt
    assert "bundle" not in receipt
    assert K_MASTER.hex() not in receipt_dump
    assert PASS not in receipt_dump
    assert_no_markers(receipt_dump)
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) & 0o777 == 0o600

    file_data = json.loads(path.read_text(encoding="utf-8"))
    assert file_data["version"] == 1
    assert file_data["mode"] == "biscuit"
    assert file_data["seal_id"] == seal_id
    assert file_data["session_id"] == SID
    assert isinstance(file_data["token_b64"], str) and file_data["token_b64"]
    assert file_data["token_b64"] not in receipt_dump
    assert file_data["claims"]["allowed_compartments"] == [
        "summary_public",
        "redacted_diff",
    ]
    assert file_data["claims"]["exp_utc"] == NOW + 3600
    assert file_data["claims"]["max_turns"] == 3
    assert file_data["claims"]["jti"] == seal_id
    assert len(file_data["public_key_hex"]) == 64

    with Ledger(env.ledger, now_utc=NOW) as ledger:
        row = ledger.get_seal(seal_id)
    assert row["mode"] == "biscuit"
    assert row["session_id"] == SID
    assert row["allowed_compartments"] == ["redacted_diff", "summary_public"]
    assert row["max_turns"] == 3
    assert row["exp_utc"] == NOW + 3600
    assert row["turns_used"] == 0

    rendered = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=str(path),
    )
    assert rendered["status"] == "OK"
    assert rendered["seal_id"] == seal_id
    assert rendered["turn_index"] == 1
    assert set(rendered["compartments"]) == {"summary_public", "redacted_diff"}
    for comp, wrapped in rendered["compartments"].items():
        assert wrapped.startswith(anti_leak.DATA_OPEN + "\n")
        assert wrapped.endswith("\n" + anti_leak.DATA_CLOSE)
        assert MARKERS[comp] in wrapped
    rendered_dump = json.dumps(rendered)
    assert "raw_pii_vault" not in rendered_dump
    assert "full_reasoning" not in rendered_dump
    assert_no_markers(rendered_dump, SENSITIVE_MARKERS)
    assert file_data["token_b64"] not in rendered_dump
    stored_turn1 = TurnStore(env.turn_dir).load_turn(SID, 1)
    raw_pii_ct = stored_turn1["compartments"]["raw_pii_vault"]["ct"]
    assert raw_pii_ct not in rendered_dump
    assert K_MASTER.hex() not in rendered_dump

    second_view = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=str(path),
    )
    assert second_view["error"] == "TURN_REPLAY"

    rendered2 = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=str(path),
    )
    assert rendered2["status"] == "OK"
    assert set(rendered2["compartments"]) == {"summary_public", "redacted_diff"}
    assert "turn2" in rendered2["compartments"]["summary_public"]

    widened = json.loads(path.read_text(encoding="utf-8"))
    widened["claims"]["allowed_compartments"].append("raw_pii_vault")
    widened_path = env.base / "widened_claims.json"
    widened_path.write_text(json.dumps(widened), encoding="utf-8")
    widened_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=3,
        subseal_ref=str(widened_path),
    )
    assert widened_result["error"] == "POLICY_INVALID"

    tampered = json.loads(path.read_text(encoding="utf-8"))
    token = tampered["token_b64"]
    flipped = ("B" if token[0] != "B" else "C") + token[1:]
    tampered["token_b64"] = flipped
    tampered_path = env.base / "tampered_token.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    tampered_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=3,
        subseal_ref=str(tampered_path),
    )
    assert tampered_result["error"] == "POLICY_INVALID"

    corrupt_path = env.base / "corrupt.json"
    corrupt_path.write_text("{not-json", encoding="utf-8")
    corrupt_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=3,
        subseal_ref=str(corrupt_path),
    )
    assert corrupt_result["error"] == "POLICY_INVALID"
    missing_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=3,
        subseal_ref=str(env.base / "does-not-exist.json"),
    )
    assert missing_result["error"] == "SUBSEAL_NOT_FOUND"

    revoked = call_tool(
        server, "codex_revoke_seal", seal_id=seal_id, reason="test revoke"
    )
    assert revoked["status"] == "OK"
    assert revoked["revoked"] is True
    assert revoked["revoked_utc"] == NOW
    revoked_view = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=3,
        subseal_ref=str(path),
    )
    assert revoked_view["error"] == "SEAL_REVOKED"


def test_biscuit_mint_validation_errors(env, monkeypatch):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    base = {
        "session_id": SID,
        "compartments": ["summary_public"],
        "ttl_minutes": 60,
        "max_turns": 3,
    }
    cases = [
        ({**base, "compartments": []}, "INVALID_COMPARTMENTS"),
        ({**base, "compartments": ["bogus"]}, "INVALID_COMPARTMENTS"),
        (
            {**base, "compartments": ["summary_public", "summary_public"]},
            "INVALID_COMPARTMENTS",
        ),
        ({**base, "ttl_minutes": 0}, "INVALID_TTL"),
        ({**base, "ttl_minutes": -1}, "INVALID_TTL"),
        ({**base, "ttl_minutes": 7 * 24 * 60 + 1}, "INVALID_TTL"),
        ({**base, "max_turns": 0}, "INVALID_MAX_TURNS"),
        ({**base, "max_turns": 1001}, "INVALID_MAX_TURNS"),
        ({**base, "mode": "other"}, "INVALID_MODE"),
        ({**base, "session_id": "wrong-session"}, "SESSION_MISMATCH"),
    ]
    for arguments, expected in cases:
        result = call_tool(server, "codex_mint_subseal", **arguments)
        assert result.get("error") == expected, (arguments, result)
        assert "status" not in result


def test_offline_bundle_mint_render_and_sensitive_reject(env, monkeypatch):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    assert seal_turn(server, "1")["turn_index"] == 1
    assert seal_turn(server, "2")["turn_index"] == 2

    receipt = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public"],
        ttl_minutes=60,
        max_turns=1,
        mode="offline_bundle",
    )
    assert receipt["status"] == "OK"
    assert receipt["mode"] == "offline_bundle"
    assert receipt["allowed_compartments"] == ["summary_public"]
    assert receipt["max_turns"] == 1
    assert receipt["exp_utc"] == NOW + 3600
    seal_id = receipt["seal_id"]
    assert seal_id.startswith("offline:")
    path = Path(receipt["path"])
    assert path.is_absolute() and path.is_file()
    receipt_dump = json.dumps(receipt)
    assert "bundle" not in receipt
    assert "token_b64" not in receipt
    assert "keys" not in receipt
    assert K_MASTER.hex() not in receipt_dump
    assert PASS not in receipt_dump
    assert_no_markers(receipt_dump)

    file_data = json.loads(path.read_text(encoding="utf-8"))
    assert file_data["version"] == 1
    assert file_data["mode"] == "offline_bundle"
    assert file_data["seal_id"] == seal_id
    assert file_data["session_id"] == SID
    assert isinstance(file_data["bundle"], dict)
    assert file_data["bundle"]["signature"]
    assert file_data["bundle"]["allowed_compartments"] == ["summary_public"]
    assert file_data["claims"]["turns"] == [1]
    assert file_data["claims"]["exp_utc"] == NOW + 3600
    assert file_data["claims"]["max_turns"] == 1
    assert file_data["claims"]["jti"] == seal_id
    assert file_data["claims"]["seal_id"] == seal_id
    bundle_keys = list(file_data["bundle"]["keys"]["1"].values())
    assert bundle_keys and all(isinstance(k, str) and k for k in bundle_keys)

    with Ledger(env.ledger, now_utc=NOW) as ledger:
        row = ledger.get_seal(seal_id)
    assert row["mode"] == "offline_bundle"
    assert row["session_id"] == SID
    assert row["allowed_compartments"] == ["summary_public"]
    assert row["max_turns"] == 1
    assert row["exp_utc"] == NOW + 3600

    turn2_not_allowed = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=str(path),
    )
    assert turn2_not_allowed["error"] == "TURN_NOT_ALLOWED"

    rendered = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=str(path),
    )
    assert rendered["status"] == "OK"
    assert rendered["seal_id"] == seal_id
    assert set(rendered["compartments"]) == {"summary_public"}
    wrapped = rendered["compartments"]["summary_public"]
    assert wrapped.startswith(anti_leak.DATA_OPEN + "\n")
    assert wrapped.endswith("\n" + anti_leak.DATA_CLOSE)
    assert MARKERS["summary_public"] in wrapped
    rendered_dump = json.dumps(rendered)
    assert "raw_pii_vault" not in rendered_dump
    assert "full_reasoning" not in rendered_dump
    assert_no_markers(rendered_dump, SENSITIVE_MARKERS)
    assert all(key not in rendered_dump for key in bundle_keys)
    assert K_MASTER.hex() not in rendered_dump

    second_view = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=str(path),
    )
    assert second_view["error"] in {"TURN_CAP_EXCEEDED", "TURN_REPLAY"}

    receipt2 = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public", "redacted_diff"],
        ttl_minutes=60,
        max_turns=2,
        mode="offline_bundle",
    )
    assert receipt2["status"] == "OK"
    path2 = Path(receipt2["path"])
    tampered = json.loads(path2.read_text(encoding="utf-8"))
    tampered["bundle"]["exp_utc"] = tampered["bundle"]["exp_utc"] + 1
    tampered_path = env.base / "tampered_bundle.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    tampered_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=str(tampered_path),
    )
    assert tampered_result["error"] == "POLICY_INVALID"

    rendered2 = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=str(path2),
    )
    assert rendered2["status"] == "OK"
    assert set(rendered2["compartments"]) == {
        "summary_public",
        "redacted_diff",
    }
    assert "turn2" in rendered2["compartments"]["summary_public"]

    sensitive_cases = [
        ["raw_pii_vault"],
        ["full_reasoning"],
        ["summary_public", "raw_pii_vault"],
    ]
    for compartments in sensitive_cases:
        rejected = call_tool(
            server,
            "codex_mint_subseal",
            session_id=SID,
            compartments=compartments,
            ttl_minutes=60,
            max_turns=1,
            mode="offline_bundle",
        )
        assert rejected["error"] == "SENSITIVE_COMPARTMENT_FORBIDDEN"

    sensitive_bundle = biscuit_policy.mint_offline_bundle(
        K_MASTER,
        session_id=SID,
        allowed_compartments=["raw_pii_vault"],
        turns=[1],
        exp_utc=NOW + 3600,
        include_sensitive=True,
    )
    public_hex = sensitive_bundle["public_key_hex"]
    sensitive_file = {
        "version": 1,
        "mode": "offline_bundle",
        "seal_id": "offline:sensitive",
        "session_id": SID,
        "public_key_hex": public_hex,
        "bundle": sensitive_bundle,
        "claims": {
            "session_id": SID,
            "allowed_compartments": ["raw_pii_vault"],
            "turns": [1],
            "exp_utc": NOW + 3600,
            "max_turns": 1,
            "jti": "offline:sensitive",
            "seal_id": "offline:sensitive",
        },
        "created_utc": NOW,
    }
    sensitive_path = env.base / "sensitive_bundle.json"
    sensitive_path.write_text(json.dumps(sensitive_file), encoding="utf-8")
    sensitive_result = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=str(sensitive_path),
    )
    assert sensitive_result["error"] == "SENSITIVE_COMPARTMENT_FORBIDDEN"


def test_policy_expiry_turn_cap_and_clock_rollback(env, monkeypatch):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    for suffix in ("1", "2", "3"):
        assert seal_turn(server, suffix)["turn_index"] == int(suffix)

    cap_receipt = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public"],
        ttl_minutes=60,
        max_turns=1,
        mode="biscuit",
    )
    assert cap_receipt["status"] == "OK"
    first = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=cap_receipt["path"],
    )
    assert first["status"] == "OK"
    capped = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=cap_receipt["path"],
    )
    assert capped["error"] in {"TURN_CAP_EXCEEDED", "TURN_REPLAY"}

    expired_receipt = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public"],
        ttl_minutes=1,
        max_turns=3,
        mode="biscuit",
    )
    assert expired_receipt["status"] == "OK"
    offline_expired = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public"],
        ttl_minutes=1,
        max_turns=1,
        mode="offline_bundle",
    )
    assert offline_expired["status"] == "OK"

    monkeypatch.setattr(server_module, "_now_utc", lambda: NOW + 61)
    expired = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=expired_receipt["path"],
    )
    assert expired["error"] == "SEAL_EXPIRED"
    expired_offline = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=1,
        subseal_ref=offline_expired["path"],
    )
    assert expired_offline["error"] == "SEAL_EXPIRED"

    monkeypatch.setattr(server_module, "_now_utc", lambda: NOW - 61)
    rollback = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload("4"),
        compartments=seal_compartments("4"),
    )
    assert rollback["error"] == "CLOCK_ROLLBACK"
    assert TurnStore(env.turn_dir).list_turns(SID) == [1, 2, 3]


def test_session_mismatch_and_expired_unlock(env, monkeypatch):
    server = make_server(env, monkeypatch, register=False, unlocked=True)
    monkeypatch.setattr(
        kb,
        "load_unlocked_master",
        lambda vault_path, now_utc=None: kb.UnlockedMaster(
            k_master=K_MASTER,
            sid="different-session",
            vault_path=str(env.vault.resolve()),
            expires_utc=MASTER_EXP,
        ),
    )
    mismatch = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload(),
        compartments=seal_compartments(),
    )
    assert mismatch["error"] == "SESSION_MISMATCH"

    monkeypatch.setattr(
        kb,
        "load_unlocked_master",
        lambda vault_path, now_utc=None: kb.UnlockedMaster(
            k_master=K_MASTER,
            sid=SID,
            vault_path=str(env.vault.resolve()),
            expires_utc=NOW - 1,
        ),
    )
    expired = call_tool(
        server,
        "codex_seal_turn",
        session_id=SID,
        symbolic_payload=seal_payload(),
        compartments=seal_compartments(),
    )
    assert expired["status"] == "LOCKED_OUT_OF_BAND"
    assert expired["error"] == "LOCKED_OUT_OF_BAND"


def test_security_hygiene_logging_and_stdout(env, monkeypatch, capsys):
    server = make_server(env, monkeypatch, register=True, unlocked=True)
    assert call_tool(server, "codex_status")["state"] == "UNLOCKED"
    assert seal_turn(server, "1")["turn_index"] == 1
    rendered = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=1
    )
    assert rendered["status"] == "OK"
    assert seal_turn(server, "2")["turn_index"] == 2
    receipt = call_tool(
        server,
        "codex_mint_subseal",
        session_id=SID,
        compartments=["summary_public"],
        ttl_minutes=60,
        max_turns=3,
    )
    assert receipt["status"] == "OK"
    file_data = json.loads(Path(receipt["path"]).read_text(encoding="utf-8"))
    token_b64 = file_data["token_b64"]
    sub_rendered = call_tool(
        server,
        "codex_render_view",
        session_id=SID,
        turn_index=2,
        subseal_ref=receipt["path"],
    )
    assert sub_rendered["status"] == "OK"
    missing = call_tool(
        server, "codex_render_view", session_id=SID, turn_index=99
    )
    assert missing["error"] == "TURN_NOT_FOUND"

    captured = capsys.readouterr()
    assert captured.out == ""
    combined = captured.out + captured.err
    assert PASS not in combined
    assert K_MASTER.hex() not in combined
    assert token_b64 not in combined
    assert_no_markers(combined)

    handlers = server_module.LOGGER.handlers
    assert handlers
    for handler in handlers:
        assert isinstance(handler, logging.StreamHandler)
        assert handler.stream is sys.stderr
        assert any(
            isinstance(item, server_module.SecretScrubbingFilter)
            for item in handler.filters
        )
        assert isinstance(
            handler.formatter, server_module.SecretScrubbingFormatter
        )

    scrubbed = server_module.scrub_log_text(
        "passphrase=hunter2 k_master="
        + K_MASTER.hex()
        + " token_b64="
        + "A" * 64
    )
    assert "hunter2" not in scrubbed
    assert K_MASTER.hex() not in scrubbed
    assert "A" * 64 not in scrubbed
    assert "[REDACTED]" in scrubbed

    class BoomLedger:
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "boom token_b64=SECRETTOKEN k_master=" + K_MASTER.hex()
            )

    monkeypatch.setattr(server_module, "Ledger", BoomLedger)
    internal = call_tool(server, "codex_revoke_seal", seal_id="some-seal")
    assert internal == {"error": "INTERNAL_ERROR", "message": "internal error"}
    captured2 = capsys.readouterr()
    assert captured2.out == ""
    assert "SECRETTOKEN" not in captured2.err
    assert K_MASTER.hex() not in captured2.err
    assert "boom" not in captured2.err
    assert "internal failure" in captured2.err


def test_env_defaults_paths_and_main(env, monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    for var in (
        "ONYX_VAULT",
        "ONYX_LEDGER",
        "ONYX_TURNS",
        "ONYX_SUBSEALS",
    ):
        monkeypatch.delenv(var, raising=False)

    paths = server_module.resolve_paths()
    vault = (tmp_path / "aegis_master.sealed.json").resolve()
    assert paths["vault"] == vault
    assert paths["ledger"] == Path(
        str(vault) + ".ledger.sqlite3"
    ).resolve()
    assert paths["turn_dir"] == Path(str(vault) + ".turns").resolve()
    assert paths["subseal_dir"] == Path(str(vault) + ".lenses").resolve()
    assert all(path.is_absolute() for path in paths.values())

    monkeypatch.setenv("ONYX_VAULT", str(env.vault))
    monkeypatch.setenv("ONYX_LEDGER", str(env.base / "env-ledger.sqlite3"))
    monkeypatch.setenv("ONYX_TURNS", str(env.base / "env-turns"))
    monkeypatch.setenv("ONYX_SUBSEALS", str(env.base / "env-lenses"))
    server = server_module.create_server()
    attached = server._onyx_paths
    assert Path(attached["vault"]) == env.vault.resolve()
    assert Path(attached["ledger"]) == (env.base / "env-ledger.sqlite3").resolve()
    assert Path(attached["turn_dir"]) == (env.base / "env-turns").resolve()
    assert Path(attached["subseal_dir"]) == (env.base / "env-lenses").resolve()
    assert all(Path(value).is_absolute() for value in attached.values())

    explicit = server_module.resolve_paths(
        env.vault, env.base / "explicit.sqlite3", env.base / "t", env.base / "s"
    )
    assert explicit["ledger"] == (env.base / "explicit.sqlite3").resolve()
    assert explicit["turn_dir"] == (env.base / "t").resolve()
    assert explicit["subseal_dir"] == (env.base / "s").resolve()

    captured_kwargs = []
    run_calls = []

    class FakeServer:
        def run(self, transport="stdio", **kwargs):
            run_calls.append((transport, kwargs))

    def fake_create_server(**kwargs):
        captured_kwargs.append(kwargs)
        return FakeServer()

    monkeypatch.setattr(server_module, "create_server", fake_create_server)
    code = server_module.main(
        [
            "--vault",
            str(env.vault),
            "--ledger",
            str(env.ledger),
            "--turn-dir",
            str(env.turn_dir),
            "--subseal-dir",
            str(env.subseal_dir),
        ]
    )
    assert code == 0
    assert captured_kwargs == [
        {
            "vault_path": str(env.vault),
            "ledger_path": str(env.ledger),
            "turn_dir": str(env.turn_dir),
            "subseal_dir": str(env.subseal_dir),
        }
    ]
    assert run_calls == [("stdio", {})]
    assert capsys.readouterr().out == ""


def test_subprocess_stdio_jsonrpc_and_no_secret_leak(tmp_path):
    import subprocess

    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    existing_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(repo_root)
        if not existing_path
        else str(repo_root) + os.pathsep + existing_path
    )
    cmd = [
        sys.executable,
        "-m",
        "onyx.mcp_server.server",
        "--vault",
        str(tmp_path / "vault.json"),
        "--ledger",
        str(tmp_path / "ledger.sqlite3"),
        "--turn-dir",
        str(tmp_path / "turns"),
        "--subseal-dir",
        str(tmp_path / "lenses"),
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(repo_root),
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "codex_status", "arguments": {}},
            },
        ]
        lines = []
        for request in requests:
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            if "id" in request:
                line = proc.stdout.readline()
                assert line.strip(), "server closed standard output early"
                lines.append(line.strip())
        proc.stdin.close()
        remaining_out, stderr_text = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    assert proc.returncode == 0
    stdout_text = "\n".join(lines) + remaining_out
    responses = {}
    for line in lines:
        parsed = json.loads(line)
        assert isinstance(parsed, dict)
        assert parsed.get("jsonrpc") == "2.0"
        assert ("result" in parsed) or ("error" in parsed)
        if "id" in parsed:
            responses[parsed["id"]] = parsed
    for line in remaining_out.splitlines():
        if not line.strip():
            continue
        parsed = json.loads(line)
        assert parsed.get("jsonrpc") == "2.0"
    assert set(responses) == {1, 2, 3}
    names = [tool["name"] for tool in responses[2]["result"]["tools"]]
    assert names == EXPECTED_TOOLS
    status_text = responses[3]["result"]["content"][0]["text"]
    status = json.loads(status_text)
    assert status["state"] == "LOCKED_OUT_OF_BAND"
    assert status["protocol_version"] == "1.0"
    combined = stdout_text + stderr_text
    assert PASS not in combined
    assert K_MASTER.hex() not in combined
    assert_no_markers(combined)
