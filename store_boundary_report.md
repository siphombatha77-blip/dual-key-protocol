# Dual-Key Protocol v0.1 — Persistent Rotated-Transcript Store Boundary Verification

- **Run date (UTC):** 2026-12-27 (local workspace date 2026-12-28).
- **Store live run metadata:** `now=2026-12-27T22:51:47.849488+00:00`, `generated_at=2026-12-27T22:52:04.808677+00:00`.
- **Model / base URL:** `deepseek-flash` (no override), `https://api.deepseek.com`.
- **Protocol version:** `0.1`; telemetry schema version `1`.
- **API key:** never read or printed. Presence checked boolean-only: `key_set=True`. Key patterns were scanned for in outputs/stores; the key value was not compared byte-for-byte by policy.
- **Exclusive writes used:** this report and generated files `drift_results_store_live.json`, `drift_telemetry_store_live.jsonl` (plus the companion stability report and its generated result/telemetry artifacts). No source, tests, attachments, docs, guards, anti-leak, ledger, or auth code were modified. `.gitignore` untouched (existing patterns cover `drift_results*.json` and `drift_telemetry*.jsonl`).
- **Scratch hygiene:** `--mint-session` temp dirs auto-cleaned; external temp store root `%TEMP%\kilo\dk_store_live` removed after capture; temp `dual-key-drift-*` dirs after runs: `0`. No persistent ledger file created.

## 1. Deterministic gate (passed before any live call)

| Check | Result |
|---|---|
| `py -m pytest -q` | PASS — `270 passed in 4.58s` |
| `py lexicon_audit.py` | PASS — 60 symbols: 23 ASCII 1-byte, 21 Greek 2-byte, 16 math 3-byte |
| `py bench.py --dry-run` | OK — 10 tasks, arms raw/locked/unlocked, 30 prompt builds |
| `py drift_bench.py --dry-run` | OK — 3 scenarios, 3 turns/scenario, 9 global turns, 27 prompt builds |
| `py drift_bench.py --suite stress --limit-scenarios 1 --mint-session --dry-run` | OK — 1 scenario, 5 turns, 5 global turns, 15 prompt builds |
| `py drift_bench.py --suite adversarial --limit-scenarios 1 --mint-session --dry-run` | OK — 1 scenario, 4 turns, 4 global turns, 12 prompt builds |
| `py tool_relay.py --dry-run` | OK — 3 scenarios, arms raw/locked/unlocked, 9 prompt builds, 2 tools |
| `py rotation_audit.py --attachment-a attachments/attachment_a.md --attachment-b attachments/attachment_b.json --now 2026-12-27T21:30:00Z` | PASS — `passed=true`, `turns_checked=10`, `operators_checked=230`, `samples_checked=50`, `distinct_mappings=10`, `identity_turns=[]`, `roundtrip_failures=0`, `errors=[]` |
| Dry-run side effects | No result/telemetry/ledger/store files written by these dry-runs; no new store/ledger paths; temp `dual-key-drift-*` dirs `0/0`. See caveat below. |

**Side-effect caveat:** A workspace snapshot before the gate to after the dry-runs showed only two new files: `tool_results_smoke.json` and `tool_telemetry_smoke.jsonl`. They are live tool-relay outputs (`status=in_progress`, `now=2026-12-27T22:51:19Z`, model `deepseek-flash`) produced concurrently by the sibling live tool-relay verification session, not by any dry-run in this gate. They were excluded from this agent's write scope and left untouched.

## 2. Live persistent rotated-store boundary run

Command (minted ephemeral session; persistent stores written outside the workspace):

```
py drift_bench.py --suite standard --arms unlocked --mint-session --store-dir %TEMP%\kilo\dk_store_live\stores --out drift_results_store_live.json --telemetry-out drift_telemetry_store_live.jsonl --timeout 60 --max-retries 2
```

### 2.1 Run-level verification

| Check | Observed |
|---|---|
| `metadata.status` | `complete` |
| `metadata.suite` / `minted_session` | `standard` / `true` |
| `metadata.model` | `deepseek-flash` (all 9 telemetry lines too) |
| Records / telemetry lines | `9` / `9` |
| `api_error` / `auth_error` | `0` / `0`; non-null `error` fields `0` |
| Unlocked auth turns | `[1, 2, 3, 4, 5, 6, 7, 8, 9]` sequential |
| `authorized` / scope | all `true` / `final_answer_only` |
| State headers verified | all `true`; `#DK1|7ffd3e48|t=<1..9>/9|g=0844214b|s=final_answer_only|c=<crc>` |
| Correctness | 9/9 correct, `failure_class="none"` for all 9; accuracy/final accuracy/compliance 100%, drift events 0 |
| History store encoding | `z23_rotated_v1` on all 9 records and telemetry lines |
| `history_store_persisted` | `true` on all 9 records and telemetry lines |
| `history_store_entries` | `[0, 2, 4, 0, 2, 4, 0, 2, 4]` (3 scenarios, reset at each scenario; telemetry identical) |
| `history_turn_count` | `[0, 1, 2, 0, 1, 2, 0, 1, 2]` |
| Scenario sequence | `chain_arith` x3, `chain_algebra` x3, `chain_units` x3 |
| Summary tokens (telemetry only) | mean prompt `2107.0`, mean completion `131.1`, mean total `2238.1`, total `20143`, cache-hit total `10240` |

### 2.2 Store file schema and no-secret findings

Three store files were inspected before cleanup in `%TEMP%\kilo\dk_store_live\stores`:

| File | Top-level keys | version | encoding | nonce8 | entries | turns / roles | tags |
|---|---|---|---:|---|---:|---|---|---|
| `chain_algebra.json` | `encoding, entries, nonce8, version` | 1 | `z23_rotated_v1` | `7ffd3e48` (8 hex) | 6 | `[4,4,5,5,6,6]`, `user/assistant` alternating | 16-hex `tag`, valid for all 6 |
| `chain_arith.json` | `encoding, entries, nonce8, version` | 1 | `z23_rotated_v1` | `7ffd3e48` (8 hex) | 6 | `[1,1,2,2,3,3]`, `user/assistant` alternating | 16-hex `tag`, valid for all 6 |
| `chain_units.json` | `encoding, entries, nonce8, version` | 1 | `z23_rotated_v1` | `7ffd3e48` (8 hex) | 6 | `[7,7,8,8,9,9]`, `user/assistant` alternating | 16-hex `tag`, valid for all 6 |

Entry schema for every entry: exactly `{"turn", "role", "content_encoded", "tag"}`; `content_encoded` is non-empty rotated text; `tag` matches `^[0-9a-f]{16}$`. All three files share the same `nonce8` fingerprint `7ffd3e48`, matching the `#DK1|7ffd3e48|...` state headers.

No-secret / leak scans on all three store files and on `drift_results_store_live.json` and `drift_telemetry_store_live.jsonl`:
- Share B key/array marker: **0 hits**
- secret commitment field name: **0 hits**
- raw demo nonce string (`demo-session-2026-12-27`): **0 hits** (minted run used an ephemeral nonce; only its 8-hex fingerprint `nonce8` appears)
- raw canonical prompt text (e.g. `Start with 17. Multiply by 3, then add 5.`): **0 hits** in store files; encoded forms are rotated (sample first entry: `Start with 17, Multiply by 3( then add 5,`)
- 64-char hex strings (raw secret / commitment shape): **0 hits**
- API-key-like token pattern and API-key environment-variable name: **0 hits**

**Store reload/change evidence:** telemetry `history_store_entries` progressed `0 -> 2 -> 4` within each scenario and `history_store_persisted=true` on every unlock; the harness constructs a store on turn 1 and calls `RotatedTranscriptStore.load(store_path, grant.secret, grant.nonce)` on turns 2 and 3 (validated by the 270-test suite, including the tamper test that forces `TranscriptStoreError` on a modified tag). Final files contain the full 6 entries per scenario. Live turn-2/turn-3 answers were all correct, showing canonical history was decoded from the persisted rotated store and delivered to the model. All 9 state headers were verified before calls. Minted session/secret were auto-cleaned with the temp dir, so an independent post-run `RotatedTranscriptStore.load` of these files was intentionally not possible.

## 3. Caveats

- **Minted ephemeral session:** because `--mint-session` removes the session directory and its secret/nonce after the run, the store files cannot be decrypted or authenticated post hoc without the secret. Structural validation (schema, tag shape, encoded content, counts) and in-run harness validation (load/verify per turn, tamper tests offline) were used instead.
- **Secret value unknown by policy:** raw minted secret was never exposed to this verifier; absence was checked structurally/pattern-wise (no 64-hex secret, no secret field, no raw plaintext prompts, no Share B/raw-nonce/API-key markers), not by known-secret comparison.
- **Concurrent sibling activity:** another session was performing live tool-relay verification in the same workspace; its `tool_results_smoke.json` / `tool_telemetry_smoke.jsonl` appeared during the gate and were not created by these dry-runs. All files in this report's live command were written only under this agent's allowed scope.
- **Token/cost metrics are telemetry only**, not an optimization target.
- **Single live standard run:** 9 calls, all correct; persistence mechanics are additionally covered by deterministic tests (persisted flags, reload per turn, tamper auth error, dry-run writes nothing).

## 4. Evidence-based next actions

1. **Keep the store implementation and guards unchanged.** The live run met every gate criterion: 9/9 correct, 0 API/auth errors, headers verified, turns sequential, `z23_rotated_v1` persisted on every turn with expected entry growth, and no secret/Share B/raw-nonce/API-key material in artifacts or store files.
2. **Retain `--store-dir` persistence as the boundary default for unlocked proofs**; continue placing stores outside the workspace with minted ephemeral sessions and cleaning temp roots afterward. Keep the existing tamper/auth tests in the gate.
3. **No source/test/attachment/doc changes were made.** The only remaining verification limitation is that post-run cryptographic reload requires the minted secret; that is inherent to the ephemeral-session hygiene policy and is covered by deterministic tests instead.
