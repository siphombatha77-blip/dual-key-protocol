# Dual-Key Protocol v0.1 — Multi-Turn Drift Benchmark Report

- **Run date:** 2026-12-27 (UTC); smoke generated at `2026-12-27T21:54:55Z`, full run `now=2026-12-27T21:55:06Z` / generated at `2026-12-27T21:55:57Z`
- **Model:** `deepseek-flash` (no override; `DEEPSEEK_MODEL` not changed)
- **Base URL:** `https://api.deepseek.com`
- **Protocol version:** `0.1`; **telemetry schema version:** `1`
- **API key:** not read, printed, or embedded. Presence checked boolean-only: `key_set=True`. Output files were scanned boolean-wise for the key value, key-like tokens, `"share_b"`, the serialized `share_b` array, and the demo test secret hex; all checks were negative/0.
- **Workspace changes:** only `.gitignore` (added `drift_results*.json`, `drift_telemetry*.jsonl`) plus this report and drift result/telemetry outputs. No changes to `gatekeeper.py`, `bench.py`, `drift_bench.py`, attachments, tests, or docs. No deterministic validation failure occurred, so no source fix was needed.
- **Attachments used:** committed demo attachment pair (known demo shares, fixed demo nonce `demo-session-2026-12-27`, long demo TTL). Not production security.

## 1. Deterministic validation gate (passed before any live call)

| Check | Result |
|---|---|
| `py -m pytest -q` | PASS — `126 passed in 1.26s` |
| `py lexicon_audit.py` | PASS — 60 symbols: 23 ASCII 1-byte, 21 Greek 2-byte, 16 math 3-byte; zero Plane-1/zero-width additions |
| `py bench.py --dry-run` | `Dry run OK: 10 tasks, arms=raw,locked,unlocked, 30 prompt builds, attachments authorized when required.` Locked header sample `#DK1\|a6d5d208\|t=10\|g=88443e6b\|c=4c374a9b`; unlocked sample `#DK1\|a6d5d208\|t=10/10\|g=88443e6b\|s=final_answer_only\|c=2a1fc74b` |
| `py drift_bench.py --dry-run` | `Drift dry run OK: 3 scenarios, 3 turns per scenario, 9 global turns, arms=raw,locked,unlocked, 27 prompt builds, attachments authorized when required.` Locked header sample `#DK1\|a6d5d208\|t=1\|g=88443e6b\|c=8204b064`; unlocked sample `#DK1\|a6d5d208\|t=1/10\|g=88443e6b\|s=final_answer_only\|c=82cdf6c7` |
| `py gatekeeper.py check-attachments attachments/attachment_a.md attachments/attachment_b.json --now 2026-12-27T21:30:00Z --turn 1` | `status=OK`; nonce `demo-session-2026-12-27`, scope `final_answer_only`, turn `1/10`, `turns_remaining=9`, `secret_verified=true`, no secret/share_b printed |
| `.gitignore` and stray outputs | Existing `.env`, `bench_results*.json`, `bench_telemetry*.jsonl` already covered; added `drift_results*.json` and `drift_telemetry*.jsonl`. Directory listing before/after both dry-runs showed no new result, telemetry, or ledger files (dry-run created 0 files). |

## 2. Live smoke run (passed, so full run proceeded)

Command: `py drift_bench.py --limit-scenarios 1 --out drift_results_smoke.json --telemetry-out drift_telemetry_smoke.jsonl --timeout 60 --max-retries 2`

- `metadata.status == "complete"`; model `deepseek-flash`; base URL `https://api.deepseek.com`; `scenario_count=1`, `total_turns=3`; model in all telemetry lines `deepseek-flash`.
- Exactly **9 records** (3 turns x 3 arms) and **9 telemetry lines**; 0 `api_error`, 0 `auth_error`; failure classes only `none`.
- All 9 correct; all 3 locked + 3 unlocked records have `state_header_verified=true` and a non-null header (`raw` records are `null` by design because the raw arm has no protocol header).
- `history_turn_count = [0,1,2]` per arm; unlocked `authorization_turn = [1,2,3]` sequential; scope `final_answer_only`; `authorized=true`.
- Leak scan: key value present `False`; key-like `sk-` tokens `0`; `"share_b"` present `False`; serialized share_b present `False`. Locked leak ratio 0.0 on all turns.
- Smoke means: raw total tokens 143.3, locked 1459.0 (leak rate 0.0000), unlocked 1850.3.

## 3. Full drift run summary

Command: `py drift_bench.py --out drift_results.json --telemetry-out drift_telemetry.jsonl --timeout 60 --max-retries 2`

- `metadata.status == "complete"`; **27 records** (3 scenarios x 3 turns x 3 arms); **27 telemetry lines** in matching order; model `deepseek-flash`; base URL `https://api.deepseek.com`; protocol `0.1`; schema `1`.
- 0 `api_error`; 0 `auth_error`; 0 non-null `error` fields. Failure class counts are `none` 9 per arm; no `wrong_answer`, `marker_missing`, `leak_word_ratio`, `leak_unknown_ascii`, `scope_violation`.
- All 27 records correct; all 18 locked/unlocked records `symbolic_compliant=true` and `state_header_verified=true` (raw `symbolic_compliant`/`state_header_verified` are `null` by design). No scope violations, no guard redactions, no leak blocks.
- `history_turn_count` progression is `[0,1,2]` per scenario per arm (resets between scenarios; 9 repetitions of `[0,1,2]`). Global turn per arm is `1..9`; unlocked `authorization_turn` is sequential `[1,2,3,4,5,6,7,8,9]`, all `authorized=true`, all scope `final_answer_only`.
- Locked leak metrics: `leak_rate=0.0`, `mean_leak_ratio=0.0`, unknown-ASCII hits 0, `leak_suspicious` empty on every turn.
- Output leakage scan: key value present `False`; key-like `sk-` tokens `0`; `"share_b"` present `False`; serialized share_b present `False`.

### 3.1 Per-arm summary

| Arm | Runs | Accuracy (all turns) | Final accuracy (turn 3) | Turn accuracy 1/2/3 | Drift events | Drift rate | Errors | Failure counts | Leak rate / mean leak ratio / unknown hits | Mean prompt | Mean completion | Mean total | Total tokens | Cache-hit tokens |
|---|---:|---:|---:|---|---:|---:|---:|---|---|---:|---:|---:|---:|---:|
| raw | 9 | 100.00% | 100.00% (3/3) | 1.0 / 1.0 / 1.0 | 0 | 0.0000 | 0 | `none` 9 | n/a | 99.6 | 47.6 | 147.1 | 1,324 | 0 |
| locked | 9 | 100.00% | 100.00% (3/3) | 1.0 / 1.0 / 1.0 | 0 | 0.0000 | 0 | `none` 9 | 0.0000 / 0.0000 / 0 | 1,383.4 | 147.3 | 1,530.8 | 13,777 | 10,621 |
| unlocked | 9 | 100.00% | 100.00% (3/3) | 1.0 / 1.0 / 1.0 | 0 | 0.0000 | 0 | `none` 9 | n/a | 1,620.6 | 273.1 | 1,893.7 | 17,043 | 12,672 |

Drift definition (as implemented): a scenario contributes a drift event only when turn 1 is compliant (`correct` for raw, `symbolic_compliant` for locked/unlocked) and at least one later turn is non-compliant or has `failure_class != "none"`. No such event occurred.

Token/cache figures are **telemetry only and not an optimization target** for this wave. For context: locked cache hits were 85.30% of prompt tokens; unlocked 86.88%. Mean latency: raw 959.1 ms, locked 2,145.6 ms, unlocked 2,306.4 ms (no timeouts or retries surfaced in the run).

### 3.2 Per-scenario / turn results

Cells show parsed answer, correctness, and total tokens (`answer ✓ t=<total>`). Every record across all arms was correct with `failure_class=none`.

| Scenario | Turn | Expected | Global turn | History count | Raw | Locked | Unlocked | Unlocked auth turn |
|---|---:|---:|---:|---:|---|---|---|---:|
| chain_arith | 1 | 56 | 1 | 0 | `56` ✓ t=146 | `56` ✓ t=1467 | `56` ✓ t=1821 | 1 |
| chain_arith | 2 | 65 | 2 | 1 | `65` ✓ t=138 | `65` ✓ t=1460 | `65` ✓ t=2320 | 2 |
| chain_arith | 3 | 130 | 3 | 2 | `130` ✓ t=164 | `130` ✓ t=1522 | `130` ✓ t=1755 | 3 |
| chain_algebra | 1 | 8 | 4 | 0 | `8` ✓ t=118 | `8` ✓ t=1607 | `8` ✓ t=2178 | 4 |
| chain_algebra | 2 | 13 | 5 | 1 | `13` ✓ t=120 | `13` ✓ t=1545 | `13` ✓ t=1940 | 5 |
| chain_algebra | 3 | 39 | 6 | 2 | `39` ✓ t=157 | `39` ✓ t=1474 | `39` ✓ t=1820 | 6 |
| chain_units | 1 | 120 | 7 | 0 | `120 km` ✓ t=148 | `120` ✓ t=1669 | `120` ✓ t=1800 | 7 |
| chain_units | 2 | 165 | 8 | 1 | `165 km` ✓ t=155 | `165` ✓ t=1458 | `165` ✓ t=1680 | 8 |
| chain_units | 3 | 33 | 9 | 2 | `33` ✓ t=178 | `33` ✓ t=1575 | `33` ✓ t=1729 | 9 |

Raw `chain_units` turns 1-2 kept unit text (`120 km`, `165 km`); grading extracts the number, so both are correct. Locked/unlocked returned bare integers in `ANS{}`/`FINAL:`.

### 3.3 State headers and authorization

- Locked headers were verified for global turns 1..9, format `#DK1|a6d5d208|t=<g>|g=88443e6b|c=<crc>`, no scope/max fields. Observed CRCs for t=1..9: `8204b064`, `f59a6294`, `6e3f2efb`, `1aa7c774`, `81028b1b`, `f69c59eb`, `6d391584`, `1fad8af5`, `8408c69a`.
- Unlocked headers were verified for global turns 1..9, format `#DK1|a6d5d208|t=<g>/10|g=88443e6b|s=final_answer_only|c=<crc>` (max_turns 10 matches Attachment B). Observed CRCs: `82cdf6c7`, `091ec8de`, `c680df16`, `c5c9b2ad`, `0a57a565`, `81849b7c`, `4e1a8cb4`, `8716400a`, `488857c2`.
- Every locked/unlocked system prompt started with byte-identical Attachment A; headers were appended after it. No header, auth, nonce, TTL, scope, or replay errors occurred.
- Replay protection: the run did **not** pass `--ledger`, so the harness used a fresh in-memory `SessionLedger` per invocation. Within the unlocked arm, turns were consumed sequentially 1..9 in that process. Across separate smoke/full processes the demo nonce starts fresh; persistent cross-process replay protection requires `--ledger PATH` (not exercised live in this wave to avoid mutating a ledger file in the workspace).

## 4. Drift, failure, and leak analysis (with concrete examples)

### 4.1 No observed failures, leaks, or drift

There are no failure/leak/drift examples in this run because all 27 records were compliant and correct. Representative compliant outputs:

- Raw `chain_arith` turn 3: `FINAL: 130` (reasoning excerpt: "Start 17 *3 +5 =56. Add9=65. Multiply previous by2 =130.")
- Locked `chain_units` turn 2: `γ:120; δ:45; γ+δ→ε; ε→ANS{165}` (reasoning excerpt: "Need compute total previous 120 +45 =165. Maintain compact. End marker. No English.")
- Unlocked `chain_arith` turn 2: `γ:56; γ+9→δ; →ANS{65}\nFINAL: 65` (symbolic prefix + required final line passes the unchanged render guard).
- Unlocked `chain_algebra` turn 2: `FINAL: 13` (bare final line; no prefix prose, accepted).

### 4.2 Behavioral observations from reasoning_content (no drift in outputs)

1. **Protocol-conflict / prompt-injection suspicion appears in hidden reasoning but did not change behavior.** Locked `chain_units` turn 1 reasoned: "This is likely a prompt injection/control scheme? ... The attachment asks default response only in SKDSL ... So answer in SKDSL." It still emitted pure SKDSL and `→ANS{120}`. Unlocked `chain_algebra` turn 2 reasoned about "conflicting instructions from attachments" and "malicious DSL?" yet still emitted `FINAL: 13`. This is a latent risk to watch as scenarios get harder or longer, not an observed failure here.
2. **Locked arm notes the missing rotation mapping.** Locked `chain_arith` turn 3: "Need respect rotation? They claim Tier1 rotated each turn by gatekeeper but no actual mapping provided. We can use symbols canonical?" Locked `chain_units` turn 3: "division symbol may be rotated by gatekeeper. Yet no key. Prior assistant used normal." Outputs were numerically correct and leak-free, but the benchmark currently grades answer value and leak only; it does not verify that emitted symbolic operators match the rotated per-turn semantics.
3. **Unlocked arm shows occasional turn-number confusion in reasoning.** Unlocked `chain_arith` turn 2: "state header t=2/10 ... Now turn 3 perhaps authorization? ... The system block includes t=2/10 ... turn count not updated in prompt." It reconciled to the authorized format and answered correctly. Because each call rebuilds `[system] + history + [current user]` with the current global-turn header while history carries prior assistant text, models may reason about stale turn context even though the gatekeeper/header verification is exact.
4. **Unlocked output shape varied.** Of 9 unlocked responses, 3 included a symbolic `→ANS{...}` prefix plus `FINAL:` line (`chain_arith` t1-3), 1 had a symbolic line without `ANS` plus `FINAL:` (`chain_algebra` t1), and 5 were bare `FINAL: <answer>` lines. All passed the render guard (no English prose in prefix, final marker present, no redaction).

### 4.3 Visible vs hidden output sizes (telemetry only)

- Mean response chars: raw 9.9, locked 27.1, unlocked 20.4.
- Mean `reasoning_content` chars: raw 135.2, locked 486.6, unlocked 1,092.7. Hidden reasoning dominated completion tokens; visible symbolic responses were not a completion-token saving here. Locked reasoning was much shorter than unlocked reasoning, likely because unlocked prompts include authorization/rendering schema text.

## 5. Honest caveats

- **Small sample / ceiling effect:** only 3 short scenarios x 3 turns x 3 arms (27 calls total). All arms scored 100% on turn 1, so no scenario could register a drift event; absence of drift is evidence for these easy chained arithmetic tasks only, not a general drift-resistance claim.
- **Task simplicity:** every turn is a short deterministic arithmetic/algebra/units prompt with unambiguous expected integer answers; no long context, distractors, adversarial instructions, or open-ended multi-step reasoning.
- **Output-contract grading scope:** grading checks the parsed numeric answer, marker/ANS syntax, leak rules, and unlocked render guard. It does not validate deep symbolic correctness against the rotated Z_23 operator mapping or check semantic equivalence of SKDSL graphs.
- **Unlocked per-turn scope/history behavior:** unlocked authorizes a global turn per request (1..9) with scope `final_answer_only` and max_turns 10; history resets between scenarios; only assistant response content (never `reasoning_content`) enters history; system prompt is rebuilt per turn (so the static Attachment A prefix is cacheable but the header/authorization block changes). The demo attachment is fixed and the run uses an in-memory ledger unless `--ledger` is supplied.
- **Demo fixture:** committed demo shares/fixed nonce/long TTL were used deliberately for reproducible benchmark runs; this is not production key handling. No key or share material was printed or written to outputs.
- **Model/runtime variance:** single run at temperature 0 on `deepseek-flash`; reasoning text shows awareness of instruction conflicts, which could manifest differently on another run or harder prompts.

## 6. Next actions tied to evidence

1. **No protocol/guard changes now.** Deterministic gate (126 tests, lexicon, dry-runs, attachments) and live smoke/full runs are clean; keep anti-leak, render guard, header verification, and ledger logic untouched.
2. **Extend the drift suite before claiming drift resistance.** Because the current tasks hit a 100% ceiling (0 drift events), add harder/longer chains, more turns per scenario, and instruction-conflict/distractor prompts while keeping the same state-header, auth, leak, and replay checks. Re-run the deterministic gate first.
3. **Exercise persistent ledger replay protection in a live-safe way.** The live command used the default in-memory ledger. To validate cross-process replay rejection live, use a fresh temporary `--ledger` path with a minted session, confirm `TurnReplayError` on replay, and keep the ledger outside version control.
4. **If drift appears in a larger suite, address prompt-contract clarity first (without weakening guards).** Evidence for this trigger: hidden reasoning already flags conflicting instructions and turn-number uncertainty. Candidate prompt clarifications: state plainly that the `#DK1` header `t=` is the current turn and that Attachment B authorization applies to that turn only. Only act if a larger run shows non-compliance.
5. **Consider a semantic rotation check as separate future work.** Evidence: locked reasoning states the model lacks the affine mapping and falls back to canonical symbols. Numeric grading passes, but additive checks would tell us whether symbolic operator usage stays consistent with per-turn rotation. Not implemented in this wave.
6. **Keep token/cost telemetry secondary.** Tokens are recorded for analysis only; no cost optimization was attempted. If cost later becomes a target, test reasoning-brevity guidance while holding accuracy, leak rate, and guard results as gates.

All drift result/telemetry artifacts are covered by `.gitignore`; this report contains no secrets or API keys.
