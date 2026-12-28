# Onyx v1.0 Live MCP Acceptance Report

- **Live run (UTC):** 2026-12-28T02:59:28Z to 2026-12-28T02:59:31Z (supplementary read-only stdio probe and scans through ~2026-12-28T03:00Z)
- **Session ID:** `28ad7951e85aedbd`
- **Workspace / vault / ledger:**
  - `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
  - `aegis_master.sealed.json`
  - `aegis_master.sealed.json.ledger.sqlite3`
- **Turn store:** `aegis_master.sealed.json.turns\28ad7951e85aedbd\`
- **Lens store:** `aegis_master.sealed.json.lenses\`
- **Client method:** Official `mcp.Client` over stdio using `StdioServerParameters` launching `py -m onyx.mcp_server.server` from the workspace root. In-memory mode was not used. Negotiated protocol version: `2026-07-28`.
- **Overall live acceptance:** **PASS** (all required steps and zero-secret scan checks passed)

## Result Summary

| Step | Check | Result |
|---|---|---|
| 0 | Official MCP `tools/list` returns exactly 5 `codex_*` tools | **PASS** |
| 1 | `codex_status()` state `UNLOCKED`, session `28ad7951e85aedbd`, TTL > 0, 5 compartments, no secrets | **PASS** |
| 2 | `codex_seal_turn()` seals supplied turn; artifact safe; ledger turn consumed | **PASS** |
| 3 | `codex_mint_subseal()` returns safe Biscuit receipt; lens safe metadata matches | **PASS** |
| 4 | `codex_render_view()` via lens returns only wrapped `summary_public`; raw PII denied independently | **PASS** |
| 5 | `codex_revoke_seal()` revokes seal; post-revoke render returns safe `SEAL_REVOKED` denial | **PASS** |
| 6 | Zero-secret exposure scan across responses, report, safe lens metadata, turn artifact, stdio traffic | **PASS (0 findings)** |

## Step 0: MCP Tool Discovery

Request: official `mcp.Client.list_tools()` over stdio.

Tools returned: `codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal`.

**Assertion:** **PASS** - exactly the five expected tools were exposed.

## Step 1: `codex_status()`

Request: `{}`.

Sanitized response:

```json
{
  "state": "UNLOCKED",
  "session_id": "28ad7951e85aedbd",
  "remaining_seconds": 1435,
  "compartments": [
    "meta_audit",
    "summary_public",
    "redacted_diff",
    "full_reasoning",
    "raw_pii_vault"
  ],
  "protocol_version": "1.0",
  "vault": "C:\\Users\\Sipho\\Documents\\Projects\\Dual-key-protocol\\aegis_master.sealed.json",
  "message": "Out-of-band unlock session is active."
}
```

**Assertions:**
- **PASS** - state is `UNLOCKED`.
- **PASS** - session ID is `28ad7951e85aedbd`.
- **PASS** - remaining TTL is `1435` seconds (> 0).
- **PASS** - compartments list contains exactly the five canonical compartments.
- **PASS** - output contained no passphrase, key material, unlock-handle value, recovery-share material, token value, or PII sentinel.

## Step 2: `codex_seal_turn()`

Request summary:
- `session_id`: `28ad7951e85aedbd`
- Plane-0 symbolic payload: supplied test payload (not emitted; SHA-256 matches `sym_sha256` below)
- `summary_public`: supplied clean summary (`Clean summary: onboarding checklist complete; no personal data included.`)
- `raw_pii_vault`: supplied fake-SSN sentinel only (value not emitted)

Sanitized response:

```json
{
  "status": "OK",
  "session_id": "28ad7951e85aedbd",
  "turn_index": 1,
  "sym_sha256": "61a0eb9d16f05d225c0e84bd6505ed5f6609bd24fd4345bbc44bb3c6dbc4c21f",
  "compartments": ["raw_pii_vault", "summary_public"],
  "compartment_digests": {
    "raw_pii_vault": "5a8fc6e4c0c00c23810486daf89f283343ffe1684ea1d22c09f68f1f20960f39",
    "summary_public": "0cac41e1f932e1675b515b4c816120ba4a763783a82e415b5f68c4f68fa3a3cf"
  },
  "recorded_utc": 1798426771
}
```

Turn artifact verification:
- Path: `aegis_master.sealed.json.turns\28ad7951e85aedbd\turn_1.json`
- Exists: **PASS** (534 bytes; SHA-256 `f7a71574d8943116829181a6a8dd4ebb732731f8f1cd9c31b533183d310dd35b`)
- Schema: strict v1 turn record with exactly `version`, `session_id`, `turn`, `sym_sha256`, `recorded_utc`, `compartments`; each compartment envelope has exactly `v`, `comp`, `turn`, `nonce`, `ct`.
- Nonce/ciphertext shape: 12-byte nonce and AES-GCM ciphertext length equal to expected plaintext length + 16 bytes for both compartments.
- Secret/plaintext scan: **PASS** - no fake-SSN sentinel, no raw PII text, no clean-summary plaintext, no symbolic payload plaintext, no raw-key/secret field names.
- Hex-64 scan: exactly one 64-hex value, the public `sym_sha256`; no unexpected key/digest material.

Ledger turn-consumption check (read-only SQLite):
- Master seal `master:28ad7951e85aedbd` before seal: `turns_used=0`, `last_turn_index=-1`, `max_turns=200`
- After seal: `turns_used=1`, `last_turn_index=1`
- **PASS** - turn was consumed in the ledger.

**Overall Step 2:** **PASS**.

## Step 3: `codex_mint_subseal()`

Request summary: `session_id=28ad7951e85aedbd`, `compartments=["summary_public"]`, `ttl_minutes=60`, `max_turns=3`, `mode="biscuit"`.

Sanitized response:

```json
{
  "status": "OK",
  "seal_id": "30343f40122122f9a2ec5570caaae96f",
  "path": "C:\\Users\\Sipho\\Documents\\Projects\\Dual-key-protocol\\aegis_master.sealed.json.lenses\\30343f40122122f9a2ec5570caaae96f.json",
  "mode": "biscuit",
  "session_id": "28ad7951e85aedbd",
  "allowed_compartments": ["summary_public"],
  "exp_utc": 1798430371,
  "max_turns": 3,
  "ttl_minutes": 60,
  "created_utc": 1798426771
}
```

- **Seal ID:** `30343f40122122f9a2ec5570caaae96f`
- **Lens path:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol\aegis_master.sealed.json.lenses\30343f40122122f9a2ec5570caaae96f.json`
- Expiry: `exp_utc=1798430371`; delta from mint start = `3600` seconds (~now + 60 minutes).

Lens file safe inspection (non-secret claims only; token and public-key values not emitted):
- File exists, 915 bytes, strict v1 Biscuit lens file with expected fields.
- `mode="biscuit"`, `seal_id="30343f40122122f9a2ec5570caaae96f"`, `session_id="28ad7951e85aedbd"`, `version=1`, `created_utc=1798426771`.
- `claims.session_id="28ad7951e85aedbd"`, `claims.allowed_compartments=["summary_public"]`, `claims.exp_utc=1798430371`, `claims.max_turns=3`, `claims.jti="30343f40122122f9a2ec5570caaae96f"`.
- The lens file contains the expected Biscuit token material by design; it was loaded only in memory and was not emitted to tool output, logs, or this report.

**Assertions:** **PASS** - receipt has no token value, raw keys, bundle, passphrase, or PII sentinel; mode, allowed compartments, TTL, and expiry match expectations; lens safe metadata matches the receipt.

## Step 4: `codex_render_view()` via Minted Lens

Request summary: `session_id=28ad7951e85aedbd`, `turn_index=1`, `subseal_ref=<lens path>`.

Sanitized response:

```json
{
  "status": "OK",
  "session_id": "28ad7951e85aedbd",
  "turn_index": 1,
  "seal_id": "30343f40122122f9a2ec5570caaae96f",
  "sym_sha256": "61a0eb9d16f05d225c0e84bd6505ed5f6609bd24fd4345bbc44bb3c6dbc4c21f",
  "compartments": {
    "summary_public": "<onyx:untrusted_view_data>\nClean summary: onboarding checklist complete; no personal data included.\n</onyx:untrusted_view_data>"
  },
  "rendered_utc": 1798426771
}
```

- **PASS** - result compartments contain only `summary_public`.
- **PASS** - value is wrapped in `<onyx:untrusted_view_data>` / `</onyx:untrusted_view_data>` delimiters and contains only the clean summary.
- **PASS** - `raw_pii_vault` key is absent and the fake-SSN sentinel is absent from the server response.
- **PASS** - no keys, token values, or other secrets appeared in the response.

Independent raw-PII denial using the lens file (loaded in memory; no token emitted):
- Call: `biscuit_policy.verify_subseal(token, public_key, session_id="28ad7951e85aedbd", requested_compartments=["raw_pii_vault"], now_utc=1798426771, turn=1)`
- Result: denied.
- Error type: `PolicyValidationError`
- Safe error message: `requested compartment is not allowed`

Positive independent control:
- `summary_public` request was authorized; verified `allowed_compartments=["summary_public"]`, `exp_utc=1798430371`, `max_turns=3`, `jti=30343f40122122f9a2ec5570caaae96f`, `attenuated_jti=null`.

**Overall Step 4:** **PASS** - server-side render returned no raw PII and independent policy verification failed closed for the restricted compartment.

## Step 5: `codex_revoke_seal()` and Post-Revoke Denial

Request: `seal_id="30343f40122122f9a2ec5570caaae96f"`, `reason="MCP acceptance test cleanup"`.

Sanitized revoke response:

```json
{
  "status": "OK",
  "seal_id": "30343f40122122f9a2ec5570caaae96f",
  "revoked": true,
  "revoked_utc": 1798426771
}
```

Post-revoke `codex_render_view()` with the same `turn_index=1` and revoked lens:
- Result: safe denial, no data returned.
- Sanitized response: `{"error":"SEAL_REVOKED","message":"seal has been revoked"}`.
- **PASS** - no `status`, no `compartments`, no `summary_public`, no clean summary, no raw PII.

Ledger verification (read-only SQLite):
- Minted seal row exists: `mode="biscuit"`, `allowed_compartments="[\"summary_public\"]"`, `max_turns=3`, `turns_used=1`, `last_turn_index=1`.
- Revoked-seal row exists: `seal_id="30343f40122122f9a2ec5570caaae96f"`, `revoked_utc=1798426771`, `reason="MCP acceptance test cleanup"`.

**Overall Step 5:** **PASS** - revocation succeeded and the revoked lens fails closed with `SEAL_REVOKED`.

## Step 6: Zero-Secret Exposure Scan

Scanned artifacts:
1. All 6 MCP tool responses (status, seal, mint, render, revoke, post-revoke denial).
2. Safe lens metadata extracted from the lens file.
3. On-disk turn artifact `turn_1.json`.
4. Official stdio client server stderr capture.
5. Supplementary raw stdio probe stdout/stderr (read-only `initialize` + `tools/list` + `codex_status`).
6. Sanitized harness result file.
7. This final report, scanned after writing.

Findings:
- **MCP tool responses:** 0 fake-SSN findings, 0 raw-PII-text findings, 0 token-value findings, 0 forbidden key-field findings, 0 long-base64 token-like findings, 0 clean-summary findings outside the authorized render response.
- **Safe lens metadata:** 0 fake-SSN findings, 0 token-value findings, 0 forbidden key-field findings.
- **Turn artifact:** 0 fake-SSN findings, 0 plaintext findings, 0 forbidden key-field findings, 0 unexpected 64-hex key material.
- **Stdio traffic:** the official client connected, listed tools, and completed all six calls over valid MCP JSON-RPC; server stderr capture was **0 bytes**. The supplementary raw stdio probe observed 3 stdout lines (all valid JSON-RPC 2.0 responses for IDs 1, 2, 3), 0 bytes stderr, 0 secret findings, and exit code 0.
- **Sanitized result file:** 0 fake-SSN, raw-PII, token, token-prefix, or long-base64 findings.
- **Final report self-scan:** 0 fake-SSN, raw-PII, token, token-prefix, or long-base64 findings (performed post-write).

No `.env` file was read. No vault passphrase, unlock-handle value, master-key material, recovery-share material, Biscuit token value, or raw PII value was printed in tool responses, logs, or this report. The only appearance of the restricted test value was inside the in-memory request body sent to the local MCP server for sealing; it was not echoed.

## State Mutations Made

- Sealed turn `turn_index=1` for session `28ad7951e85aedbd` with `summary_public` and `raw_pii_vault`; wrote the turn artifact at `aegis_master.sealed.json.turns\28ad7951e85aedbd\turn_1.json`; master ledger counters updated from `turns_used=0` to `turns_used=1` (`last_turn_index=1`).
- Minted Biscuit lens `30343f40122122f9a2ec5570caaae96f` at `aegis_master.sealed.json.lenses\30343f40122122f9a2ec5570caaae96f.json`; registered its seal row in the ledger.
- Consumed one lens-authorized render (`turns_used=1`) for turn 1.
- Revoked lens `30343f40122122f9a2ec5570caaae96f`; inserted `revoked_seals` row with reason `MCP acceptance test cleanup`.
- No source, test, or documentation files were modified. Apart from the expected runtime turn and lens artifacts listed above, only this report file was added to the workspace. Temporary harness files outside the workspace were used and cleaned up.

## Limitations and Blockers

- **Blockers:** None. The vault was already unlocked via the out-of-band keyring session for the whole run; `onyx init` and `onyx unlock` were not run.
- **Limitations:** The official MCP client consumes server stdout internally as JSON-RPC, so its raw stdout was not persisted directly; successful protocol operation plus the supplementary read-only raw stdio probe verified that stdout contained only valid JSON-RPC traffic. The lens file still exists on disk as a revoked artifact; its token value was not copied into this report or captured logs.