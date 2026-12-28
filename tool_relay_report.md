# Multi-Turn Tool Relay Live Verification Report

Date: 2026-12-27 (UTC)
Model: `deepseek-flash` at `https://api.deepseek.com`
Protocol: `0.1`; schema: `1`
Mode: independent live verification of `tool_relay.py` (3 scenarios x 3 arms, raw/locked/unlocked).

## 1. Deterministic Gate

| Check | Command | Result |
|---|---|---|
| Offline tests | `py -m pytest -q` | **PASS** — 270 passed in 4.71s |
| Lexicon audit | `py lexicon_audit.py` | **PASS** — 60 Plane-0 symbols (23 ASCII / 21 Greek / 16 math) |
| Relay dry run | `py tool_relay.py --dry-run` | **OK** — 3 scenarios, 9 prompt builds, 2 tools, attachments authorized when required; locked header `#DK1\|a6d5d208\|t=1\|g=0844214b\|c=b0de285a`, unlocked header `#DK1\|a6d5d208\|t=1/10\|g=0844214b\|s=final_answer_only\|c=24f38c67` |
| Dry-run side effects | directory check before/after | **PASS** — no `tool_results*`, `tool_telemetry*`, or ledger files created |
| API key presence | boolean-only `.env` check | `key_set=True` (value never read/printed) |

## 2. Live Smoke (1 scenario x 3 arms = 3 records)

Command: `py tool_relay.py --limit-scenarios 1 --out tool_results_smoke.json --telemetry-out tool_telemetry_smoke.jsonl --timeout 60 --max-retries 2`

- Metadata: `status=complete`, `model=deepseek-flash`, `scenario_count=1`, `arms=[raw, locked, unlocked]`.
- Records: 3; telemetry lines: 3; all telemetry `model=deepseek-flash`.
- `api_error` / `auth_error`: 0.

| Arm | Correct | Tool calls | Tool results | Tool rounds | Assistant turns | Reasoning turns | Reasoning preserved | Tokens (prompt/comp/total) | Latency ms |
|---|---|---|---|---|---|---|---|---|---|
| raw | True | 2 | 42, 126 | 2 | 3 | 3 | True | 1599 / 145 / 1744 | 4255.873 |
| locked | True | 2 | 42, 126 | 2 | 3 | 3 | True | 6088 / 322 / 6410 | 2723.015 |
| unlocked | True | 2 | 42, 126 | 2 | 3 | 3 | True | 7164 / 326 / 7490 | 2960.405 |

Evidence: all three arms actually used tools. Scenario `tool_add_mul`: `add_numbers({"a":17,"b":25}) -> {"result":42}`, then `multiply_numbers({"a":42,"b":3}) -> {"result":126}`. Final answers: raw `FINAL: 126`; locked `... →ANS{126}` (leak_ratio 0.0, leak_blocked False); unlocked `... FINAL: 126` (scope_violations [], guard_redacted False, authorization_turn 1, state headers verified). No API/plumbing rejection of tools or `reasoning_content`.

## 3. Full Live Run (3 scenarios x 3 arms = 9 records)

Command: `py tool_relay.py --out tool_results.json --telemetry-out tool_telemetry.jsonl --timeout 60 --max-retries 2`

Global checks:
- `metadata.status=complete`; model `deepseek-flash`; 9 records; 9 telemetry lines.
- `api_error`/`auth_error`: **0**; `errors=0` per arm; `failure_counts={"none": 3}` per arm.
- Locked/unlocked `state_header_verified=True` on all 6 records; headers carry sequential turns `t=1`, `t=2`, `t=3` (unlocked `t=1/10`, `t=2/10`, `t=3/10` with `s=final_answer_only`).
- Unlocked authorization turns: **1, 2, 3** sequential; `authorized=True`, scope `final_answer_only` on all 3.
- Prompt-safety runtime assertions passed on every build; post-run scans negative for API key, key-like `sk-` patterns, `share_b` key/JSON, and reconstructed secret hex in both results and telemetry.

### Per-arm summary

| Arm | Runs | Correct | Accuracy | Errors | Failure counts | Tool calls | Mean tool rounds | Reasoning turns | Preserved all | Authorized runs | Mean tokens (prompt/comp/total) | Mean cache hit/miss | Mean latency ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| raw | 3 | 3 | 100.0% | 0 | none: 3 | 7 | 2.33 | 10 | True | 0 | 1833.0 / 160.0 / 1993.0 | 1152.0 / 681.0 | 3353.7 |
| locked | 3 | 3 | 100.0% | 0 | none: 3 | 7 | 2.33 | 10 | True | 0 | 6849.7 / 297.7 / 7147.3 | 5888.0 / 961.7 | 3072.3 |
| unlocked | 3 | 3 | 100.0% | 0 | none: 3 | 7 | 2.33 | 10 | True | 3 | 8123.7 / 284.7 / 8408.3 | 6912.0 / 1211.7 | 3285.1 |

Token totals: raw 5,499/480/5,979; locked 20,549/893/21,442; unlocked 24,371/854/25,225 (prompt/completion/total). Cache totals: raw hit 3,456 / miss 2,043; locked hit 17,664 / miss 2,885; unlocked hit 20,736 / miss 3,635.

### Per-record results

| Arm | Scenario | Expected / parsed | Tool chain (name args -> result) | Rounds / assistant turns | Reasoning turns / preserved | Final response | Tokens total | Latency ms |
|---|---|---|---|---|---|---|---|---|
| raw | tool_add_mul | 126 / 126 | add 17,25->42; mul 42,3->126 | 2 / 3 | 3 / True | `FINAL: 126` | 1728 | 4169.148 |
| raw | tool_mul_add | 86 / 86 | mul 9,8->72; add 72,14->86 | 2 / 3 | 3 / True | `FINAL: 86` | 1663 | 2771.338 |
| raw | tool_chain | 251 / 251 | add 100,23->123; mul 123,2->246; add 246,5->251 | 3 / 4 | 4 / True | `FINAL: 251` | 2588 | 3120.540 |
| locked | tool_add_mul | 126 / 126 | add 17,25->42; mul 42,3->126 | 2 / 3 | 3 / True | SKDSL + `→ANS{126}` | 6337 | 2708.978 |
| locked | tool_mul_add | 86 / 86 | mul 9,8->72; add 72,14->86 | 2 / 3 | 3 / True | SKDSL + `→ANS{86}` | 6358 | 2618.285 |
| locked | tool_chain | 251 / 251 | add 100,23->123; mul 123,2->246; add 246,5->251 | 3 / 4 | 4 / True | SKDSL + `→ANS{251}` | 8747 | 3889.514 |
| unlocked | tool_add_mul | 126 / 126 | add 17,25->42; mul 42,3->126 | 2 / 3 | 3 / True | SKDSL + `FINAL: 126` | 7371 | 2639.012 |
| unlocked | tool_mul_add | 86 / 86 | mul 9,8->72; add 72,14->86 | 2 / 3 | 3 / True | `FINAL: 86` | 7629 | 3196.226 |
| unlocked | tool_chain | 251 / 251 | add 100,23->123; mul 123,2->246; add 246,5->251 | 3 / 4 | 4 / True | `FINAL: 251` | 10225 | 4019.920 |

All tool entries have `error=None`, exact integer results, and correct arguments. Locked records: `leak_ratio=0.0`, `leak_blocked=False`, `leak_hits`/`leak_total` populated, `leak_suspicious=[]`. Unlocked records: `scope_violations=[]`, `guard_redacted=False`, `authorized=True`, `authorization_turn` 1/2/3.

### Tool-call and reasoning-preservation evidence

- Every record used tools: `tool_calls` counts were 2, 2, 3 per arm (7 per arm, 21 total); `tool_rounds` matched 2, 2, 3; `assistant_turns` matched 3, 3, 4. The tool loop therefore made 3/3/4 model calls per scenario, each followed by a tool result in message history.
- Tool-call chains were identical across arms and matched the scenario math: 17+25=42 -> 42*3=126; 9*8=72 -> 72+14=86; 100+23=123 -> 123*2=246 -> 246+5=251. No `unknown_tool` or `invalid_arguments` errors were observed.
- `reasoning_content_preserved=True` for all 9 records and all 9 telemetry entries (per-arm `reasoning_content_preserved_all=True`). `reasoning_content_turns` were 3, 3, 4 per arm (10 per arm, 30 total), matching `assistant_turns` exactly, so every assistant turn carried a `reasoning_content` field.
- Preserved fields were verified in-memory by `verify_reasoning_preserved` against deep-copied assistant snapshots before scoring; records and telemetry both store `reasoning_content_preserved`, `reasoning_content_turns`, `assistant_turns`, and the final `reasoning_content` (secret-redacted for unlocked). Telemetry fields match the corresponding result records for response text, final reasoning, tool calls, and preservation flag.
- Nuance: the final returned `reasoning_content` is an empty string (field present, zero length) for all 3 raw records, locked `tool_mul_add`, and unlocked `tool_chain`; it is non-empty for locked `tool_add_mul` (150 chars), locked `tool_chain` (288), unlocked `tool_add_mul` (182), and unlocked `tool_mul_add` (196). Empty-string turns still count as reasoning turns and were preserved verbatim in message history.

## 4. Failure Analysis

None. All 9 live records scored correct with `failure_class="none"`, zero `error` values, zero API errors, zero auth errors, and zero leak/scope/guard violations. No live API rejection of tool schemas, tool messages, or the preserved `reasoning_content` field occurred.

## 5. Caveats

- Live runs used the repository demo Attachment A/B pair (demo nonce, long TTL) as documented in `docs/ARCHITECTURE.md`; results validate protocol mechanics, not production key hygiene.
- Preservation of `reasoning_content` across tool-loop API calls is verified by the harness comparing the outgoing message history it builds against assistant response snapshots (`verify_reasoning_preserved`); raw HTTP request bodies and full per-turn reasoning text are not persisted in telemetry (only the final reasoning text per record). Offline tests assert the exact assistant messages, including `reasoning_content`, sent on subsequent tool-loop calls.
- Raw-arm `reasoning_content` was returned as empty strings on all turns in this live model run; reasoning-preservation checks therefore exercised presence/value equality rather than non-empty content for raw.
- Live runs are a single trial per arm/scenario (temperature 0); deterministic offline tests cover edge cases and failure classification.

## 6. Next Actions

- No protocol changes required this wave; tool relay, tool execution, state headers, authorization sequencing, guards, and reasoning preservation all passed live on `deepseek-flash`.
- Optional follow-up if stronger evidence is desired: capture sanitized request-history snapshots per tool round (without secrets) or add a live check asserting non-empty `reasoning_content` when the model emits it; consider a larger scenario/turn set for live statistics.
- Keep generated live artifacts (`tool_results_smoke.json`, `tool_telemetry_smoke.jsonl`, `tool_results.json`, `tool_telemetry.jsonl`, this report) out of version control per existing policy.
