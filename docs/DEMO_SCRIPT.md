# Onyx v1.0 — 90-Second Launch Demo Script

Audience: terminal + Kilo Code walkthrough. Target runtime: **90 seconds**.
**Rendered videos:** I.R.I.S. Video Studio Pro produced two cuts: the **3-minute full product tour** `demo/onyx_v1_demo_180s.mp4` (182.06s, 1280x720, 30fps, 13 scenes: passphrase UX, recovery, ledger, Lens modes, tokenizer audit, metrics, threat model) and the **90-second launch trailer** `demo/onyx_v1_demo_720p.mp4` (89.0s, 8 scenes). Both use smooth static typography, real TTS narration (`en-ZA-LukeNeural`), storyboards, subtitles, posters, and the render report ([demo/IRIS_VIDEO_PRO_REPORT.md](../demo/IRIS_VIDEO_PRO_REPORT.md)); linked in the README's "Demo Videos" section and detailed in [demo/README.md](../demo/README.md). This 90-second script remains the manual live terminal + Kilo Code walkthrough.

Use only a throwaway demo vault and **fake demo PII** (`DEMO-FAKE-SSN: 000-00-0000`). Placeholder paths use `C:\demo\onyx-demo\` on Windows or `~/onyx-demo/` on generic shells.

## Safety and recording notes (read before recording)

- **Never show a real passphrase, API key, `.env`, vault key, recovery card, or Biscuit token value.** Use a throwaway demo vault only.
- **Passphrase flow:** `--generate-passphrase` shows the generated passphrase once in the local **Local Terminal Confirmation Box** on a local TTY. Copy it directly to a password manager. For a screen recording, run `init` off-camera or crop/blur the confirmation box; at `unlock`, type the passphrase into the hidden `getpass` prompt. Never paste the passphrase into Kilo Code, chat, shell arguments, or a prompt. For a pre-staged recording, a local `--password-file` outside the camera view is acceptable; never show its contents.
- **Optional recovery cards:** `--recovery` creates SLIP-0039 2-of-3 cards, printed only to a local TTY. Do not show cards on camera; store them offline. Omit `--recovery` or use `--no-recovery` if not demonstrating recovery.
- **Fake data only:** the only PII in this demo is `DEMO-FAKE-SSN: 000-00-0000` in `raw_pii_vault`. Never use real personal data, credentials, or production secrets.
- **Unlock TTL:** unlock with `--ttl 30m`. After the demo, run `py -m onyx lock`, revoke the Lens, and delete the throwaway demo directory (vault, ledger, turns, lenses).
- **Do not display** the lens JSON file (`token_b64`), the turn artifact ciphertext, recovery cards, or any `*.unlock` sidecar contents.

## Setup before the 90-second timer

- Create/choose a throwaway working directory: `C:\demo\onyx-demo` (Windows) or `~/onyx-demo` (generic shell).
- Confirm the package/CLI is importable (`py -m onyx --version` -> `onyx 1.0.0`) and Kilo Code is open on the demo workspace with the Onyx MCP server available (refresh the MCP tool list if needed).
- The terminal and Kilo Code are visible side by side. Prompts below are what you paste/type into Kilo Code chat.

## Timecoded script

### 0:00–0:07 — Hook + create sealed vault

**Spoken line:** "Onyx is PGP and programmable view keys for AI sessions. Everything stays local: we create an argon2id vault, then unlock it out-of-band for MCP."

**Windows PowerShell (from the demo directory):**

```powershell
New-Item -ItemType Directory -Force C:\demo\onyx-demo | Out-Null
Set-Location C:\demo\onyx-demo
py -m onyx init demo.sealed.json --generate-passphrase --recovery
```

**Generic shell note:**

```sh
mkdir -p ~/onyx-demo && cd ~/onyx-demo
python3 -m onyx init demo.sealed.json --generate-passphrase --recovery
```

**Expected output beats:**
- `demo.sealed.json` v2 envelope created; ledger `demo.sealed.json.ledger.sqlite3` created.
- Local Terminal Confirmation Box shows the generated passphrase once (with character count and whitespace warning) — **off-camera/blurred**; copy it to the password manager.
- Optional recovery prompt/cards (local TTY only; do not show on camera).

---

### 0:07–0:17 — Out-of-band unlock + status

**Spoken line:** "MCP never sees the passphrase. I unlock locally out-of-band; the OS keyring stores only a handle, and the master key is cached encrypted with a 30-minute TTL."

**Command:**

```powershell
py -m onyx unlock --vault C:\demo\onyx-demo\demo.sealed.json --ttl 30m
py -m onyx status --vault C:\demo\onyx-demo\demo.sealed.json
```

**Generic shell note:** replace `C:\demo\onyx-demo\demo.sealed.json` with `"$HOME/onyx-demo/demo.sealed.json"` and `py` with `python3`.

**Expected output beats:**
- Hidden passphrase prompt (no echo).
- `status`: state `UNLOCKED`, session id, remaining TTL > 0, five compartments (`meta_audit`, `summary_public`, `redacted_diff`, `full_reasoning`, `raw_pii_vault`), no secrets.

---

### 0:17–0:27 — Install MCP into Kilo Code

**Spoken line:** "Onyx ships a five-tool local stdio MCP server. The installer writes absolute executable paths and vault/ledger environment variables. I preview it, then install it for this demo workspace."

**Commands:**

```powershell
py -m onyx mcp-install --client kilo --target C:\demo\onyx-demo\.kilo\kilo.jsonc --vault C:\demo\onyx-demo\demo.sealed.json --ledger C:\demo\onyx-demo\demo.sealed.json.ledger.sqlite3 --dry-run
py -m onyx mcp-install --client kilo --target C:\demo\onyx-demo\.kilo\kilo.jsonc --vault C:\demo\onyx-demo\demo.sealed.json --ledger C:\demo\onyx-demo\demo.sealed.json.ledger.sqlite3
```

**Generic shell note:** use `"$HOME/onyx-demo/.kilo/kilo.jsonc"` and `"$HOME/onyx-demo/demo.sealed.json"` / `"$HOME/onyx-demo/demo.sealed.json.ledger.sqlite3"` with `python3 -m onyx`.

**Expected output beats:**
- Dry-run reports the target without writing.
- Install writes a top-level `"mcp"` entry with `"type": "local"`, absolute Python command `["...python.exe", "-m", "onyx.mcp_server.server"]`, `ONYX_VAULT`/`ONYX_LEDGER`, timeout `30000`.
- In Kilo Code, refresh/approve the Onyx MCP server; tools visible: `codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal`.

---

### 0:27–0:42 — Kilo Code: status + seal turn 1

**Spoken line:** "Now in Kilo Code I ask the agent to call Onyx. Status confirms the local unlocked session, then we seal one turn: a clean public summary and fake demo PII in the raw PII vault."

**Kilo Code prompt (exact):**

```text
Use the onyx MCP server.
1. Call codex_status and show the state, session_id, and compartments.
2. Call codex_seal_turn with that session_id, symbolic_payload "demo turn 1 clean", and compartments:
   - summary_public: "Demo onboarding checklist complete. No personal data included."
   - raw_pii_vault: "DEMO-FAKE-SSN: 000-00-0000 (fake demo PII only)"
Show only the status, turn_index, compartment list, and public digests. Do not repeat the raw PII value.
```

**Expected output beats:**
- `codex_status`: `state: UNLOCKED`, 5 compartments, TTL remaining > 0.
- `codex_seal_turn`: `status: OK`, `turn_index: 1`, `compartments: ["raw_pii_vault", "summary_public"]`, `sym_sha256`, per-compartment digests only; no plaintext or fake-SSN echo.

---

### 0:42–0:56 — Mint a summary-only Lens + render `summary_public`

**Spoken line:** "I mint a one-hour Biscuit lens scoped to summary_public only. It contains no compartment keys. Rendering through the lens returns only the wrapped public summary."

**Kilo Code prompt (exact):**

```text
Use the onyx MCP server.
1. Call codex_mint_subseal with the active session_id, compartments ["summary_public"], ttl_minutes 60, max_turns 3, mode "biscuit". Show only the returned receipt metadata (seal_id, path, mode, allowed_compartments, exp_utc, max_turns, ttl_minutes, created_utc).
2. Call codex_render_view with that session_id, turn_index 1, and subseal_ref set to the returned lens path. Show the rendered result.
```

**Expected output beats:**
- Mint receipt: `status: OK`, `mode: "biscuit"`, `allowed_compartments: ["summary_public"]`, `ttl_minutes: 60`, `max_turns: 3`; no token value or keys.
- Render: `status: OK`, `turn_index: 1`, only `summary_public` present, wrapped as:
  `<onyx:untrusted_view_data>\nDemo onboarding checklist complete. No personal data included.\n</onyx:untrusted_view_data>`
- `raw_pii_vault` is absent; no fake-SSN value appears.

---

### 0:56–1:10 — Prove `raw_pii_vault` is denied

**Spoken line:** "The lens cannot read raw PII. An independent policy check requesting raw_pii_vault fails closed with PolicyValidationError; the MCP render path only ever exposes allowed compartments."

**Terminal check (run before revoking the Lens) — Windows PowerShell:**

```powershell
$lens = (Get-ChildItem C:\demo\onyx-demo\demo.sealed.json.lenses\*.json | Select-Object -First 1).FullName
py -c "import json,time,sys; from onyx.crypto import biscuit_policy as bp; d=json.load(open(sys.argv[1], encoding='utf-8')); bp.verify_subseal(d['token_b64'], d['public_key_hex'], session_id=d['session_id'], requested_compartments=['raw_pii_vault'], now_utc=int(time.time()), turn=1)" $lens 2>&1 | Select-Object -Last 2
```

**Generic shell note:**

```sh
lens="$(ls "$HOME/onyx-demo/demo.sealed.json.lenses"/*.json | head -n 1)"
python3 -c "import json,time,sys; from onyx.crypto import biscuit_policy as bp; d=json.load(open(sys.argv[1], encoding='utf-8')); bp.verify_subseal(d['token_b64'], d['public_key_hex'], session_id=d['session_id'], requested_compartments=['raw_pii_vault'], now_utc=int(time.time()), turn=1)" "$lens"
```

**Expected output beat:**
- The verifier fails closed and prints a traceback whose final line is: `PolicyValidationError: requested compartment is not allowed`. No token value is printed. (PowerShell shows the last 2 lines of the traceback; exit status of the verifier call is nonzero before the pipeline.)

---

### 1:10–1:22 — Revoke the Lens -> `SEAL_REVOKED`

**Spoken line:** "Revocation is enforced in the SQLite ledger. I revoke that lens, then the same render call fails closed with SEAL_REVOKED."

**Kilo Code prompt (exact):**

```text
Use the onyx MCP server.
1. Call codex_revoke_seal with the seal_id from the lens receipt and reason "demo cleanup". Show the revoke receipt.
2. Call codex_render_view again with the same session_id, turn_index 1, and the same lens path as subseal_ref. Show the result.
```

**Expected output beats:**
- Revoke: `status: OK`, `seal_id: <lens seal_id>`, `revoked: true`, `revoked_utc`.
- Post-revoke render: `{"error": "SEAL_REVOKED", "message": "seal has been revoked"}` with no `status`, no `compartments`, and no summary or PII data.

---

### 1:22–1:30 — Close with the threat-model line

**Spoken line:** "That's Onyx: Aegis Seal v2 cryptography seals and isolates compartments; Obsidian Codex is optional symbolic compression, not encryption; Lenses let you share exactly one view and revoke it. Local-first, no cloud, no escrow."

**Cleanup (off-camera, after the timer):**

```powershell
py -m onyx lock --vault C:\demo\onyx-demo\demo.sealed.json
Remove-Item -Recurse -Force C:\demo\onyx-demo
```

**Generic shell note:**

```sh
python3 -m onyx lock --vault "$HOME/onyx-demo/demo.sealed.json"
rm -rf ~/onyx-demo
```

## Quick expected-beats checklist

| Beat | Expected |
|---|---|
| Vault init | v2 envelope + ledger; generated passphrase copied to password manager; not shown on camera |
| Unlock TTL | `UNLOCKED`, TTL ~30m; keyring stores handle only |
| MCP install | Kilo config gains `"mcp"` local entry with absolute paths + `ONYX_VAULT`/`ONYX_LEDGER` |
| Tools | Exactly 5 tools: `codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal` |
| Seal turn | Turn 1 sealed; public digests only; fake demo PII never echoed |
| Mint/render | Biscuit lens for `summary_public`; render only wrapped summary; no `raw_pii_vault` |
| Raw PII denial | `PolicyValidationError: requested compartment is not allowed` |
| Revoke | `SEAL_REVOKED`; no data returned |
| Close | Threat-model line: Aegis Seal v2 crypto vs Obsidian Codex compression, explicitly separated |