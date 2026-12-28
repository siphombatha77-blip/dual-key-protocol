"""Safe, self-contained terminal demo for Onyx v1.0 (fake data only)."""

from __future__ import annotations

import asyncio
import json
import secrets
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp import Client

from onyx.crypto import biscuit_policy, vault
from onyx.mcp_server import keyring_bridge, server as server_module
from onyx.state.ledger import Ledger

FAKE_PII = "Client SSN: 000-00-0000"
CLEAN_SUMMARY = "Clean summary: onboarding checklist complete; no personal data included."


async def _call(client: Client, name: str, arguments: dict | None = None) -> dict:
    result = await client.call_tool(name, arguments or {})
    return json.loads(result.content[0].text)


async def run_demo() -> int:
    with tempfile.TemporaryDirectory(prefix="onyx-demo-") as tmp:
        root = Path(tmp)
        vault_path = root / "demo.sealed.json"
        ledger_path = Path(str(vault_path) + ".ledger.sqlite3")
        turn_dir = Path(str(vault_path) + ".turns")
        lens_dir = Path(str(vault_path) + ".lenses")
        passphrase = secrets.token_urlsafe(32)
        contents = vault.create_vault(vault_path, passphrase)
        with Ledger(ledger_path) as ledger:
            ledger.register_seal(
                f"master:{contents.sid}",
                contents.sid,
                "master",
                ["meta_audit", "summary_public", "redacted_diff", "full_reasoning", "raw_pii_vault"],
                20,
                4102444800,
                now_utc=int(time.time()),
            )
        unlocked = keyring_bridge.UnlockedMaster(
            k_master=contents.k_master,
            sid=contents.sid,
            vault_path=str(vault_path.resolve()),
            expires_utc=4102444800,
        )
        original_load = server_module.keyring_bridge.load_unlocked_master
        original_status = server_module.keyring_bridge.get_lock_status
        server_module.keyring_bridge.load_unlocked_master = lambda *a, **k: unlocked
        server_module.keyring_bridge.get_lock_status = lambda *a, **k: {
            "state": "UNLOCKED",
            "session_id": contents.sid,
            "expires_utc": 4102444800,
            "remaining_seconds": 1800,
        }
        try:
            server = server_module.create_server(
                vault_path=vault_path,
                ledger_path=ledger_path,
                turn_dir=turn_dir,
                subseal_dir=lens_dir,
            )
            async with Client(server) as client:
                status = await _call(client, "codex_status")
                print(f"[0:00] Session: {contents.sid}")
                print(f"[0:05] codex_status: {status['state']} | 5 sealed compartments")

                sealed = await _call(
                    client,
                    "codex_seal_turn",
                    {
                        "session_id": contents.sid,
                        "symbolic_payload": "α:1; β:2; γ→ANS{3}",
                        "compartments": {
                            "summary_public": CLEAN_SUMMARY,
                            "raw_pii_vault": FAKE_PII,
                        },
                    },
                )
                turn_index = sealed["turn_index"]
                print(f"[0:15] codex_seal_turn: turn {turn_index} sealed (raw PII isolated)")

                minted = await _call(
                    client,
                    "codex_mint_subseal",
                    {
                        "session_id": contents.sid,
                        "compartments": ["summary_public"],
                        "ttl_minutes": 60,
                        "max_turns": 3,
                        "mode": "biscuit",
                    },
                )
                print(f"[0:25] codex_mint_subseal: Lens {minted['seal_id']} (summary_public only, 1h)")

                rendered = await _call(
                    client,
                    "codex_render_view",
                    {
                        "session_id": contents.sid,
                        "turn_index": turn_index,
                        "subseal_ref": minted["path"],
                    },
                )
                rendered_keys = sorted(rendered.get("compartments", {}))
                print(f"[0:35] codex_render_view: {rendered_keys} rendered; raw_pii_vault absent")
                if FAKE_PII in json.dumps(rendered):
                    print("DEMO FAIL: raw PII leaked")
                    return 1
                lens = json.loads(Path(minted["path"]).read_text("utf-8"))
                try:
                    biscuit_policy.verify_subseal(
                        lens["token_b64"],
                        lens["public_key_hex"],
                        session_id=contents.sid,
                        requested_compartments=["raw_pii_vault"],
                        now_utc=int(time.time()),
                        turn=turn_index,
                    )
                    print("DEMO FAIL: raw_pii_vault was allowed")
                    return 1
                except biscuit_policy.PolicyValidationError as exc:
                    print(f"[0:45] raw_pii_vault denied: {type(exc).__name__}")

                revoked = await _call(
                    client,
                    "codex_revoke_seal",
                    {"seal_id": minted["seal_id"], "reason": "demo"},
                )
                print(f"[0:55] codex_revoke_seal: revoked={revoked['revoked']}")
                after = await _call(
                    client,
                    "codex_render_view",
                    {
                        "session_id": contents.sid,
                        "turn_index": turn_index,
                        "subseal_ref": minted["path"],
                    },
                )
                print(f"[1:00] post-revoke render: {after.get('error', after.get('status'))}")
                print("[1:10] demo complete — fake data only; temp vault removed")
                print("[1:15] Obsidian Codex = compression/UI dialect; Aegis Seal v2 = cryptographic confidentiality")
                return 0
        finally:
            server_module.keyring_bridge.load_unlocked_master = original_load
            server_module.keyring_bridge.get_lock_status = original_status


def main() -> int:
    return asyncio.run(run_demo())


if __name__ == "__main__":
    raise SystemExit(main())
