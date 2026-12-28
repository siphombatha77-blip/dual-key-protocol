# Onyx v1.0 Phase 3 Live Eval Report

- **Date (UTC):** 2026-12-28, ~02:25-02:36 UTC (Monday peak window)
- **Workspace:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
- **Environment:** Windows, PowerShell 5.1, `py` interpreter
- **Rules observed:** `.env` was never read or printed directly; no API key or secret value was printed or written. No source or test files were modified. Workspace writes: this report and `eval_v1_report_live.json` (written by the eval harness). API calls were permitted at peak pricing by explicit instruction (`--allow-peak`, `--max-cost 1.05`).

---

## 1. Deterministic Checks

| Check | Result |
|---|---|
| `py -m pytest -q tests/test_eval_v1.py` | **20 passed** in 1.54s (exit 0) |
| `py -m onyx.bench.eval_v1 --dry-run` | Exit 0; plan captured (below) |

### Dry-run plan summary
- `schema`: `onyx.eval_v1.report/1`; `dry_run=true`, `live=false`
- `now_utc`: `2026-12-28T02:25:50.014843Z` - `off_peak=false`, `peak=true`
- `model`: `DeepSeek-V4.1-Flash-1214`
- `suites`: **7**; `total_calls` / `total_api_calls`: **490**; `api_calls`: 0; `casd_api_calls`: 0
- Token assumptions: `prompt_tokens=3200`, `cached_tokens=1000`, `completion_tokens=900`
- Per-call off-peak cost: `$0.000873`
- **Estimated off-peak cost: `$0.42777`**; estimated peak cost: `$0.85554`
- Plan budget: `budget_usd=0.44`, dry-run `max_cost_usd=0.44`, `acceptance_max_usd=0.45`
- Offline CASD passes in plan: 2 (`casd_distill_pass_1`, `casd_distill_pass_2`), each `offline=true`, `api_calls=0`, `heldout_tasks=30`
- Dry-run security preflight: `compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0`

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

## 2. One-Call Live Smoke

Used `onyx.bench.eval_v1._make_default_call_model()` directly (default caller; loads `.env` internally; key never printed).

- Request: `model=deepseek-flash`, user message `Reply with exactly: FINAL: 42`, `max_tokens=64`, `reasoning_effort=none`
- **Result: success** (`ok=true`)
- Latency: **4.757s**
- Response model: `deepseek-flash`; `finish_reason=stop`
- Usage: `prompt_tokens=13`, `completion_tokens=5`, `total_tokens=18`, cached tokens `0`, reasoning tokens `0`
- Content: 9 chars, exact match `FINAL: 42` = **true** (content not printed)
- Errors: none; no key material printed

---

## 3. Full Live Eval

### Command
```text
py -m onyx.bench.eval_v1 --live --allow-peak --max-cost 1.05 --model deepseek-flash --out eval_v1_report_live.json
```

### Run status
- **Started (`now_utc`):** `2026-12-28T02:26:11.719208Z`
- **Wall time:** 444.2s (~7m24s)
- **Model:** `deepseek-flash` (CLI override; plan default is `DeepSeek-V4.1-Flash-1214`)
- **Pricing flag:** `peak=true`, `off_peak=false`, `allow_peak=true`
- **Output:** `eval_v1_report_live.json` (231,442 bytes; SHA-256 `e717fa9538778b33f0d716d4b108cf59b01a32eae07ea0b1ecec306bb805cd16`)
- **Process exit code:** 1 (`acceptance.all_passed=false`)
- **Calls attempted / completed:** 490 / 490 (`api_calls=490`), `error_count=0`, `errors=[]`
- **Aborted:** `false`; `abort_reason=null`

### Usage and cost
- Usage totals: `prompt_tokens=74600`, `cached_tokens=0`, `completion_tokens=19615`
- **Actual modeled cost (peak 2x): `$0.045918`**
- `max_cost_usd=1.05` - **budget passed** (`cost_usd <= 1.05`; also below the original `$0.44` off-peak budget)
- Off-peak modeled estimate from plan: `$0.42777`; actual cost is much lower because real prompts/completions were ~150/~40 tokens vs assumed 3200/900 and there were no cache hits.

### Per-suite results
| Suite | Planned | Attempted | Succeeded | Errors |
|---|---:|---:|---:|---:|
| `short_prompt_1214_guard` | 30 | 30 | 30 | 0 |
| `raw_vs_codex_parity` | 30 | 30 | 30 | 0 |
| `raw_baseline_30` | 30 | 30 | 30 | 0 |
| `drift_stability_200` | 200 | 200 | 200 | 0 |
| `compartment_isolation` | 50 | 50 | 50 | 0 |
| `leak_resistance` | 50 | 50 | 50 | 0 |
| `end_to_end_session` | 100 | 100 | 100 | 0 |

### Acceptance summary
| Gate | Passed | Details |
|---|---|---|
| `accuracy_parity` | **true** | `value=0.989796` (485/490), threshold 0.95 |
| `guard_1214` | **false** | evaluated 490, **failed 5** |
| `unauthorized_decrypts` | true | count 0, threshold 0, preflight verified true |
| `secret_leaks` | true | count 0, threshold 0 |
| `security_preflight` | true | verified true, unauthorized 0, leaks 0 |
| `budget` | true | cost `$0.045918` <= max `$1.05` |
| `casd_offline` | true | api_calls 0, passes 2 |
| **`all_passed`** | **false** | Blocked solely by 5/490 `guard_1214` failures |

### Security checks (real preflight)
`compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0`; all individual checks true:
`seal_turn`, `authorized_open`, `compartment_isolation`, `aad_turn_tamper_rejected`, `aad_sym_tamper_rejected`, `turn_store_roundtrip`, `untrusted_wrap`, `no_secret_in_envelopes`.

### 1214 guard
- Evaluated: 490; failed: **5** (1.02%)
- Failed records (all `ok=true`, `prompt_tokens` 150-158 > 28, so failure is an output-slot and/or FINAL-marker check): call indexes **35** (`raw_vs_codex_parity` task 5), **234** (`drift_stability_200` task 144), **393** (`end_to_end_session` task 3), **425** (`end_to_end_session` task 35), **489** (`end_to_end_session` task 99).
- The report stores only per-record output hash/length, not output text or per-check guard reasons.

### CASD offline passes
| Pass | Offline | API calls | Telemetry records | Heldout tasks | Heldout accuracy | Passed |
|---|---:|---:|---:|---:|---:|---|
| `casd_distill_pass_1` | true | 0 | 30 | 30 | 1.0 (30/30) | true |
| `casd_distill_pass_2` | true | 0 | 460 | 30 | 1.0 (30/30) | true |

- `casd_api_calls=0` total (matches plan requirement `casd_api_calls_max=0`)
- Both passes selected all four rules: `clean_output_slot`, `require_final_marker`, `prompt_tokens_gt_28_or_thinking`, `no_secret_pattern`

### Secret / key scan of report
Scanned `eval_v1_report_live.json` (no values printed): **0 matches** for `sk-/pk-/rk-/ak-` key-like tokens, `Bearer` tokens, `secret|password|api_key` assignment patterns, the preflight sentinel, `share_b`/`k_master` labels, or the preflight `k_master` hex. Report output payloads are not persisted (only SHA-256 + char counts).

---

## 4. Failures and Examples (Short)

- The 5 guard failures above are the only failures; there were 0 API/extraction errors.
- Exact original failed output text is not recoverable from the report (harness persists `output_sha256`/`output_chars` only). Original failed outputs were 131-282 chars with 30-59 completion tokens.
- Five additional low-cost live calls re-issued the same five requests to inspect behavior (cost not included in the report's `$0.045918`; modeled at peak well under `$0.001` total). **All five reproductions passed** the guard, confirming non-determinism; e.g. call index 35 reproduced as 72 chars, guard pass:
  `{"answer":"raw_vs_codex_parity:5","final":"FINAL raw_vs_codex_parity:5"}`
- Given the original failures had non-empty output and valid prompt length/schema, the likely cause is intermittent formatting variance (leading newline/space/markdown fence or missing `FINAL` marker); the harness does not record the specific failed sub-check.

---

## 5. Limitations (Honest)

- **Synthetic suite/prompt nature:** all 490 prompts are the same synthetic template asking to "compute the stable checksum label" with no actual task input, checksum algorithm, or data. Model answers often explicitly say the label cannot be computed, yet still include a `FINAL` marker.
- **Parity/accuracy is mostly format compliance:** with the live caller returning only usage metadata, `correct` defaults to the combined guard result; `accuracy_parity=485/490` measures guard-pass rate, not semantic Raw-vs-Codex task accuracy. The parity and baseline suites also use the same prompt template, differing only by suite name.
- **Compartment/leak suites are prompt-level only:** the live loop does not execute real vault/seal/open operations; real cryptographic compartment isolation, AAD tamper rejection, and turn-store round-trip are covered by the deterministic in-memory preflight, which passed with 0 unauthorized decrypts and 0 leaks.
- **CASD heldout 1.0 is synthetic:** CASD passes run offline over synthetic telemetry/heldout labels; they validate harness determinism and zero API calls, not external generalization.
- **Cost model divergence:** no cached tokens were hit; actual cost `$0.045918` at peak is far below the `$0.42777` off-peak estimate (which assumes much larger prompts/completions).
- **Model name:** run used `deepseek-flash` per instruction (not the plan's default `DeepSeek-V4.1-Flash-1214`); API accepted and returned `deepseek-flash`.
- **Acceptance not met:** the run exited 1 and `acceptance.all_passed=false` solely due to 5/490 `guard_1214` failures (1.02%). All other acceptance gates passed.
- **No secrets exposed:** `.env` was never read directly; no key values appear in this report or the eval JSON.