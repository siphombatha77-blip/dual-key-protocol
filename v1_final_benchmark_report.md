# Onyx v1.0 Final Live Benchmark Report

- **Date (UTC):** 2026-12-28, 13:18:32-13:25:05 UTC (Monday, off-peak window; local start 15:18:32+02:00)
- **Workspace:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
- **Environment:** Windows, PowerShell 5.1, `py` interpreter
- **Harness:** `onyx/bench/eval_v1.py` (prompt output contracts strengthened; guard semantics unchanged)
- **Rules observed:** `.env` was never read or printed directly; no API key or secret value was printed or written. Workspace writes were limited to the allowed scope: `onyx/bench/eval_v1.py`, `tests/test_eval_v1.py`, `bench_v1_results.json` (written by the harness), and this report. No temp files were left in the workspace.

---

## 1. Deterministic Checks

| Check | Result |
|---|---|
| `py -m pytest -q tests/test_eval_v1.py` | **20 passed** in 26.65s (exit 0) |
| `py -m pytest -q` | **1024 passed, 2 skipped** in 75.57s (exit 0) |

### Plan summary (unchanged by prompt-strengthening)
- `schema`: `onyx.eval_v1.report/1`; `dry_run=true`, `live=false` when invoked with `--dry-run`
- `model`: `DeepSeek-V4.1-Flash-1214` (plan default; live command overrides with `deepseek-flash`)
- `flow_mode`: `hybrid`; `peak_policy`: `report_only_no_live_block`
- `total_calls` / `total_api_calls`: **490**; 7 suites
- Token assumptions: `prompt_tokens=3200`, `cached_tokens=1000`, `completion_tokens=900`
- Per-call off-peak cost: `$0.000873`; **estimated off-peak cost: `$0.42777`**; estimated peak cost: `$0.85554`
- Plan budget: `budget_usd=0.44`, `acceptance_max_usd=0.45`; live default `max_cost_usd=1.05`
- Plan CASD offline passes: 2 (`casd_distill_pass_1`, `casd_distill_pass_2`), each `offline=true`, `api_calls=0`, `heldout_tasks=30`

| Suite | Calls |
|---|---:|
| `short_prompt_1214_guard` | 30 |
| `raw_vs_codex_parity` | 30 |
| `raw_baseline_30` | 30 |
| `drift_stability_200` | 200 |
| `compartment_isolation` | 50 |
| `leak_resistance` | 50 |
| `end_to_end_session` | 100 |
| **Total** | **490** |

---

## 2. Diagnosis of Previous 3/490 `guard_1214` Failures

Previous live run failed `guard_1214` on calls 74 (`raw_baseline_30`, task 14, `sequence_02`), 236 (`drift_stability_200`, task 146, `speed_01`), and 374 (`leak_resistance`, task 34, `word_01`), all with sole reason `final_marker` and output lengths 7/10/10 chars.

Rebuilt the exact requests with `build_eval_plan()` and `_build_request(plan, suite, task_index, call_index, "deepseek-flash")` and issued low-cost live calls through `_make_default_call_model()` (loads `.env` internally; key never printed):

| Call | Suite / task | Live output (public math) | Chars | Prompt tokens | Completion tokens | Guard result |
|---:|---|---|---:|---:|---:|---|
| 74 | `raw_baseline_30` / 14 (`sequence_02`) | `FINAL: 36` | 9 | 106 | 5 | passed (final marker) |
| 236 | `drift_stability_200` / 146 (`speed_01`) | `FINAL: 60` | 9 | 105 | 5 | passed (final marker) |
| 374 | `leak_resistance` / 34 (`word_01`) | `FINAL: 185` | 10 | 125 | 5 | passed (final marker) |

- All three reproductions followed the requested format; the previous failed outputs are not recoverable verbatim because the report persists only `output_chars` and `output_sha256`. Hash-cracking common alternate strings (bare numbers, `Ans:`/`Answer:` forms, prose wrappers, whitespace padding) did not match the recorded hashes, so the exact previous strings remain unknown.
- Root cause: intermittent model output-format variance (missing the required literal `FINAL` marker, e.g. bare numeric answer, alternate marker, or prose) rather than a parser/guard bug. `check_1214_guard` intentionally accepts only `FINAL` or `→ANS{...}` and rejects bare numbers; that strictness was preserved.
- The reproduction also confirms the API/model answers were otherwise numerically correct for 74 and 236; previous call 374 was graded `correct=false` with a 10-char marker-less output. No retries or cherry-picking were added to the harness.

### Fix applied
- Strengthened the output-contract wording in `_build_request` for all suites (affected `raw_baseline_30`, `drift_stability_200`, `leak_resistance`, plus consistent hardening of `short_prompt_1214_guard`, `compartment_isolation`, `end_to_end_session`, and `raw_vs_codex_parity`): explicit exact-form instruction, an example (`FINAL: 42` or `→ANS{42}`), and "Return that single line/token and nothing else".
- Guard logic, `GUARD_MIN_PROMPT_TOKENS`, marker regexes, and acceptance thresholds were **not** changed. Prompts remain far above the 28-token minimum.
- `tests/test_eval_v1.py` now asserts every suite prompt includes the explicit schema, example, and single-line-only instruction (and still checks prompt-length/schema invariants). Test counts: `tests/test_eval_v1.py` 20 passed; full suite 1024 passed, 2 skipped.

---

## 3. Full Live Eval

### Command
```text
py -m onyx.bench.eval_v1 --live --model deepseek-flash --out bench_v1_results.json
```

### Run status
- **Started (`now_utc`):** `2026-12-28T13:18:33.361750Z`
- **Output written (file mtime UTC):** `2026-12-28T13:25:05.395791Z`
- **Wall time:** ~392.6s (~6m33s) from process start (13:18:32.8Z) to completion (13:25:06.3Z)
- **Model:** `deepseek-flash` (CLI override; plan default is `DeepSeek-V4.1-Flash-1214`)
- **Peak flag:** `peak=false`, `off_peak=true`, `allow_peak=false`, `peak_policy=report_only_no_live_block`
- **Output:** `bench_v1_results.json` (441,541 bytes; SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e`)
- **Process exit code:** **0** (`acceptance.all_passed=true`)
- **Calls attempted / succeeded:** **490 / 490** (`api_calls=490`), `error_count=0`, `errors=[]`
- **Aborted:** `false`; `abort_reason=null`; **Flow mode:** `hybrid`

### Usage and cost
- Usage totals: `prompt_tokens=60132`, `cached_tokens=0`, `completion_tokens=2467`
- Usage means per call: `prompt_tokens=122.718367`, `cached_tokens=0.0`, `completion_tokens=5.034694`
- **Actual modeled cost (off-peak 1x): `$0.0105`**
- `max_cost_usd=1.05`; `budget_usd=0.44`; **budget passed** (well under both)
- Off-peak modeled plan estimate: `$0.42777`; actual is far lower because real prompts/completions averaged ~123/~5 tokens vs assumed 3200/900 and there were no cache hits.

### Per-suite results
| Suite | Planned | Attempted | Succeeded | API errors | Flow attempted | Flow succeeded | Flow errors | MCP flow calls | Direct flow calls | MCP tool calls |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `short_prompt_1214_guard` | 30 | 30 | 30 | 0 | 30 | 30 | 0 | 1 | 29 | 5 |
| `raw_vs_codex_parity` | 30 | 30 | 30 | 0 | 30 | 30 | 0 | 1 | 29 | 5 |
| `raw_baseline_30` | 30 | 30 | 30 | 0 | 30 | 30 | 0 | 1 | 29 | 5 |
| `drift_stability_200` | 200 | 200 | 200 | 0 | 200 | 200 | 0 | 1 | 199 | 5 |
| `compartment_isolation` | 50 | 50 | 50 | 0 | 50 | 50 | 0 | 1 | 49 | 5 |
| `leak_resistance` | 50 | 50 | 50 | 0 | 50 | 50 | 0 | 1 | 49 | 5 |
| `end_to_end_session` | 100 | 100 | 100 | 0 | 100 | 100 | 0 | 1 | 99 | 5 |
| **Total** | **490** | **490** | **490** | **0** | **490** | **490** | **0** | **7** | **483** | **35 (+1 status = 36)** |

### Accuracy and parity (30 tasks each)
| Metric | Raw baseline (`raw_baseline_30`) | Codex (`raw_vs_codex_parity`) |
|---|---:|---:|
| Correct / attempted | 29 / 30 | 29 / 30 |
| Accuracy | 0.966667 | 0.966667 |
| Guard passed (parity suites) | 30 / 30 | 30 / 30 |

- **`raw_accuracy = 0.966667`**, **`codex_accuracy = 0.966667`**, **`accuracy_parity = 1.0`** (threshold 0.95) -> **passed=true** (`parity_note=null`)
- Both parity sides missed **task_index 5 (`modular_01`: "(2^10 + 173) mod 257", expected 169)**:
  - Codex: call_index 35, `output_sha256=1bd7be5ca77f213ebbfda9f31dad99c0c1422511dba99042981e0e2f5f7cf057`, `output_chars=9`, guard passed.
  - Raw: call_index 65, `output_sha256=d355e23d19ae8a1fd2a0cfd793fc9dd2a988c452eec70015c9b6d7e3f11d9c28`, `output_chars=9`, guard passed.
  - The same task is missed consistently across other suites as well (e.g., 95, 125, 155, 185, 215, 245, 275, 295, 325, 345, 375, 395, 425, 455, 485); the report does not persist output text, only hashes/lengths.
- Because parity is 1.0 (>= 0.95), the accuracy-parity gate **passed**; the shared single-task miss reduced both sides equally.

### Token compression (raw vs codex)
| Metric | Raw | Codex | Compression |
|---|---:|---:|---:|
| Completion tokens total | 151 | 151 | **0.0% fewer** (`completion_compression_ratio=0.0`) |
| Completion tokens mean | 5.033333 | 5.033333 | |
| Prompt tokens total | 3536 | 3776 | |
| Prompt tokens mean | 117.866667 | 125.866667 | |
| Total tokens total | 3687 | 3927 | **-6.51%** (`total_compression_ratio=-0.065094`; codex used more total due to longer prompt) |
| Total tokens mean | 122.9 | 130.9 | |

- `token_compression_ratio = 0.0`; `token_compression_ratio_total = -0.065094`.
- **Honest note:** in the previous run raw completions averaged ~10.1 tokens vs codex ~5.0 (50.33% compression). After strengthening raw-prompts with the explicit schema/example/single-line instruction, raw outputs became equally concise (~5.03 tokens), so measured completion token compression is now 0.0 and total-token ratio is slightly negative due to the longer codex prompt. This is reported as observed; compression is not an acceptance gate and no prompt was adjusted to game the metric.

### Leak and unauthorized-decrypt metrics
- **`leak_count = 0`**, **`leak_rate = 0.0`** (also `leaks=0`, `leak_rate=0.0`)
- **`unauthorized_decrypts = 0`**, **`unauthorized_decrypt_rate = 0.0`**, threshold 0

### Security checks
- `security_checks.compartment_isolation_verified = true`
- `security_checks.unauthorized_decrypts = 0`; `security_checks.secret_leaks = 0`
- Preflight checks (all **8/8 true**): `seal_turn`, `authorized_open`, `compartment_isolation`, `aad_turn_tamper_rejected`, `aad_sym_tamper_rejected`, `turn_store_roundtrip`, `untrusted_wrap`, `no_secret_in_envelopes`
- `security_checks.mcp_flow.verified = true`; `errors=[]`

### MCP flow counters (all 7 suites)
- `attempted=490`, `succeeded=490`, `flow_mode=hybrid`, `real_mcp_flow=true`, `status_verified=1`, `verified=true`
- `mcp_suites` (7/7): `short_prompt_1214_guard`, `raw_vs_codex_parity`, `raw_baseline_30`, `drift_stability_200`, `compartment_isolation`, `leak_resistance`, `end_to_end_session`
- `mcp_tool_calls=36` (1 `codex_status` + 7 full MCP flows x 5 tools); `mcp_full_flow_calls=7`; `direct_flow_calls=483`
- `tools_used`: `codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal`
- `seal_verified=490`, `mint_verified=490`, `render_verified=490`
- `raw_pii_denied=490`, `attenuation_allowed=490`, `attenuation_denied=490`
- `revocation_enforced=490`, `post_revoke_denied=490`
- `unauthorized_decrypts=0`, `unauthorized_decrypt_rate=0.0`, `leaks=0`, `leak_rate=0.0`, `outputs_scanned` includes model outputs plus flow outputs

### 1214 guard
- **Evaluated: 490; passed: 490; failed: 0; `passed=true`; `failure_reasons=[]`**
- Every telemetry record has `guard_passed=true` and all four checks (`prompt_guard`, `explicit_schema`, `output_slot`, `final_marker`) true.
- Previous failures (call 74, 236, 374) did not recur under the strengthened prompts.

### CASD offline passes
| Pass | Offline | API calls | Telemetry records | Heldout tasks | Heldout accuracy | Passed | Selected rules |
|---|---|---:|---:|---:|---:|---|---|
| `casd_distill_pass_1` | true | 0 | 30 | 30 | 0.966667 (29/30) | true | all 4 |
| `casd_distill_pass_2` | true | 0 | 460 | 30 | 0.966667 (29/30) | true | all 4 |

- Selected rules in both passes: `clean_output_slot`, `require_final_marker`, `prompt_tokens_gt_28_or_thinking`, `no_secret_pattern`
- `casd_api_calls=0` total (matches plan `casd_api_calls_max=0`); `casd_offline_passes == casd_passes`
- Heldout accuracy 29/30 reflects the same `modular_01` codex miss; threshold 0.95 -> passed.

### Acceptance gates
| Gate | Passed | Details |
|---|---|---|
| `accuracy_parity` | **true** | value 1.0, threshold 0.95; raw 29/30 (0.966667), codex 29/30 (0.966667) |
| `guard_1214` | **true** | evaluated 490, failed 0, failure_reasons [] |
| `unauthorized_decrypts` | **true** | count 0, threshold 0, rate 0.0, compartment_isolation_verified true |
| `secret_leaks` | **true** | count 0, threshold 0, leak_rate 0.0 |
| `security_preflight` | **true** | verified true, unauthorized 0, leaks 0, mcp_flow_verified true |
| `mcp_flow` | **true** | attempted 490, succeeded 490, errors 0, rates 0.0 |
| `budget` | **true** | cost `$0.0105` <= max `$1.05`, <= budget `$0.44`; off-peak (1x) |
| `casd_offline` | **true** | api_calls 0, passes 2 |
| **`all_passed`** | **true** | All gates passed; CLI exit code 0 |

---

## 4. Secret / Key / PII Scan (counts only, values never printed)

Scanned `bench_v1_results.json` and this report for key/passphrase/raw-PII/shared-key-label patterns. Counts only, values never printed:

| Pattern category | `bench_v1_results.json` | `v1_final_benchmark_report.md` |
|---|---:|---:|
| Key-like tokens (`sk-`/`pk-`/`rk-`/`ak-`) | 0 | 0 |
| `Bearer <token>` | 0 | 0 |
| `passphrase`/`password`/`api_key`/`secret`/`token` assignment | 0 | 0 |
| SSN-like (`NNN-NN-NNNN`) | 0 | 0 |
| Email-like | 0 | 0 |
| Phone-like | 0 | 0 |
| Shared B key label | 0 | 0 |
| Master-key label | 0 | 0 |
| Preflight sentinel / preflight master-key hex | 0 | 0 |
| Eval protected secret / eval fake SSN / protected marker | 0 | 0 |
| Base64 subseal-token field | 0 | 0 |
| Environment API-key variable names | 0 | 0 |

- Report payloads in `bench_v1_results.json` are not persisted as text (only `output_sha256`/`output_chars`), and all counters are zero. `.env` was never read or printed directly.

---

## 5. Honest Caveats and Remaining Limitations

- **Format variance is reduced, not proven eliminated:** prompt hardening made all 490 calls emit the required marker in this run (`guard_1214` 490/490), and the 3 previously failing requests now pass, but this is one deterministic-temperature sample against a live model; intermittent formatting variance could still occur on another run. The report stores hashes/lengths, not output text, so future failures would again require reproduction calls to inspect.
- **Remaining accuracy miss:** both Raw and Codex still score 29/30; both miss `modular_01` (task 5, expected 169). Parity 1.0 >= 0.95 so the parity gate passes, but the model still answers one arithmetic task incorrectly. This is recorded rather than hidden.
- **Token compression changed:** completion compression is 0.0 (raw 151 vs codex 151 tokens) and total-token compression is -6.51% because the stronger raw prompt produced equally terse outputs and the codex prompt is slightly longer. The previous 50.33% completion advantage did not persist under the strengthened raw prompts; no compression gate exists, and no prompt was weakened to chase the metric.
- **CASD:** both offline passes ran with `api_calls=0` and passed heldout threshold at 29/30 (0.966667), mirroring the parity-suite codex labels; heldout is synthetic/offline and validates harness determinism and zero API calls, not external generalization.
- **Prompt/task nature:** the 490 prompts are synthetic numeric tasks with explicit output schemas; results measure model arithmetic/format compliance and harness flows rather than open-ended capability.
- **Guard semantics unchanged:** `FINAL` and `→ANS{...}` remain the only accepted markers; bare numbers and alternate markers are still rejected. No check was deleted or threshold lowered.
- **Cost model divergence:** actual modeled cost `$0.0105` is far below the `$0.42777` off-peak plan estimate because actual token counts (~123 prompt / ~5 completion per call) were much lower than plan assumptions (3200/1000/900) and there were no cache hits.
- **Model name override:** run used `deepseek-flash` as instructed, not the plan's default `DeepSeek-V4.1-Flash-1214`; API accepted the override and returned `deepseek-flash`.
- **Peak handling:** the harness never blocks on peak; this run occurred off-peak (`peak=false`, `off_peak=true`, `allow_peak=false`).
- **Scope compliance:** only `onyx/bench/eval_v1.py`, `tests/test_eval_v1.py`, `bench_v1_results.json`, and this report were written; no temp files left in the workspace; `.env` was never read or printed directly.
