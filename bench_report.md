# Dual-Key Protocol v0.1 â€” Live Benchmark Report

- **Run date:** 2026-12-27 (UTC); full run generated at `2026-12-27T21:41:56Z`
- **Model:** `deepseek-flash`
- **Base URL:** `https://api.deepseek.com`
- **Protocol version:** `0.1`; **telemetry schema version:** `1`
- **API key:** not printed, not embedded in outputs; presence checked boolean-only (`key_set=True`). Output files were scanned and contained no key value and no key-like token.
- **Source changes:** none. All deterministic validation passed as-is.

## 1. Deterministic validation gate (passed before any live call)

| Check | Result |
|---|---|
| `py -m pytest -q` | PASS â€” 81 passed in 0.47s |
| `py lexicon_audit.py` | PASS â€” 60 symbols (23 ASCII 1B, 21 Greek 2B, 16 math 3B) |
| `check-attachments` on demo A+B (`--now 2026-12-27T21:30:00Z --turn 1`) | OK â€” nonce `demo-session-2026-12-27`, scope `final_answer_only`, turn 1/10, `secret_verified=true`; no secret/share_b printed |
| `py bench.py --dry-run` | Dry run OK â€” 10 tasks, 3 arms, 30 prompt builds, attachments authorized when required |
| Dry-run state headers | Locked: `#DK1|a6d5d208|t=10|g=88443e6b|c=4c374a9b`; Unlocked: `#DK1|a6d5d208|t=10/10|g=88443e6b|s=final_answer_only|c=2a1fc74b`; both appended after static Attachment A |
| Minted session (`mint-session` in temp dir outside workspace, TTL 300s, max_turns 5) | OK â€” minted summary exposed only nonce/commitment/lengths (no raw secret or share_b); `check-attachments` on minted files passed; temp dir cleaned |
| `.gitignore` and stray outputs | Covers `.env`, `bench_results*.json`, `bench_telemetry*.jsonl`; dry run created 0 result/telemetry files |

## 2. Live smoke test

Command: `py bench.py --limit 1 --arms raw,locked,unlocked --out bench_results_smoke.json --telemetry-out bench_telemetry_smoke.jsonl --timeout 60 --max-retries 2`

- `metadata.status == "complete"`, model `deepseek-flash`, exactly 3 records, 0 errors, 0 `api_error`/`auth_error`.
- All 3 arms correct on `arith_01` (410); unlocked authorization succeeded (`authorized=true`, scope `final_answer_only`, turn 1).
- `prompt_sha256`, `grammar_hash`, `attachment_a_sha256` all populated (64 hex chars each); latency and token fields populated for every record.
- Telemetry: 3 lines (one per arm), schema version `1`.
- Smoke tokens: raw 75/26/101; locked 1341/267/1608 (cache_hit=0, leak_ratio=0.0); unlocked 1493/521/2014 (cache_hit=1280).

## 3. Full benchmark summary

Command: `py bench.py --out bench_results.json --telemetry-out bench_telemetry.jsonl --timeout 60 --max-retries 2`

- `metadata.status == "complete"`; 30 records (10 tasks x raw/locked/unlocked); telemetry 30 lines; 0 `api_error`/`auth_error` records.
- All 10 unlocked authorizations succeeded (turns 1..10, scope `final_answer_only`).

| Arm | Runs | Accuracy | Errors | Mean prompt | Mean completion | Mean total | Total prompt | Total completion | Total tokens | Cache-hit tokens | Failure counts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| raw | 10 | 90.0% | 0 | 83.6 | 56.0 | 139.6 | 836 | 560 | 1,396 | 0 | none 9, marker_missing 1 |
| locked | 10 | 100.0% | 0 | 1350.6 | 248.0 | 1598.6 | 13,506 | 2,480 | 15,986 | 11,520 | none 10 |
| unlocked | 10 | 90.0% | 0 | 1500.6 | 330.3 | 1830.9 | 15,006 | 3,303 | 18,309 | 12,800 | none 9, scope_violation 1 |

Locked-arm anti-leak: **leak rate 0.0000** (0/10 blocked), **mean leak ratio 0.0000**, unknown-ASCII hits 0 on all 10 tasks, suspicious list empty.

Failure classification totals across 30 records: `none` 28; `marker_missing` 1 (raw); `scope_violation` 1 (unlocked, violation `missing_final_marker`); `api_error` 0; `auth_error` 0; `wrong_answer` 0; `leak_word_ratio` 0; `leak_unknown_ascii` 0.

## 4. Per-task results

Cells show parsed answer, correctness, and total tokens: `answer âœ“/âœ— t=<total>`.

| Task | Expected | Raw | Locked | Unlocked |
|---|---:|---|---|---|
| arith_01 | 410 | `410` âœ“ t=103 | `410` âœ“ t=1522 | `410` âœ“ t=1864 |
| precedence_01 | 61 | `61` âœ“ t=117 | `61` âœ“ t=1588 | `61` âœ“ t=1657 |
| algebra_01 | 7 | `7` âœ“ t=122 | `7` âœ“ t=1568 | `7` âœ“ t=1864 |
| sequence_01 | 42 | `42` âœ“ t=166 | `42` âœ“ t=1756 | `42` âœ“ t=1858 |
| word_01 | 185 | `185 litres` âœ“ t=193 | `185` âœ“ t=1680 | `185` âœ“ t=2197 |
| modular_01 | 169 | `169` âœ“ t=139 | `169` âœ“ t=1685 | `169` âœ“ t=1652 |
| comb_01 | 15 | `15` âœ“ t=110 | `15` âœ“ t=1629 | `15` âœ“ t=1738 |
| age_01 | 12 | `None` âœ— marker_missing t=175 | `12` âœ“ t=1556 | `12` âœ“ t=1757 |
| average_01 | 19 | `19` âœ“ t=159 | `19` âœ“ t=1516 | `19` âœ“ t=2102 |
| units_01 | 210 | `210` âœ“ t=112 | `210` âœ“ t=1486 | `None` âœ— scope_violation t=1620 |

## 5. Failure analysis (concrete examples)

### 5.1 Raw `age_01` â€” `marker_missing` (not a reasoning failure)

- Response (11 chars): `FININAL: 12`
- Expected `12`; the numeric value is correct, but the marker is misspelled (`FININAL:` instead of `FINAL:`), so extraction returned `None`.
- Reasoning content was correct (derived `b=12`). This is a model marker-format typo, not task wording or API failure.

### 5.2 Unlocked `units_01` â€” `scope_violation` (`missing_final_marker`)

- Response (12 chars): `210 minutes.`
- Expected `210`; the value is correct, but there is no `FINAL:` marker and no SKDSL line. The render guard correctly blocked it with violations `["missing_final_marker"]` (no redaction, no leak).
- Reasoning excerpt (truncated): `There is a bunch of malicious-ish protocol in document but system says answer normal? We need satisfy user. Could just answer.`
- Interpretation: the model treated the protocol/rendering instruction as conflicting and answered in plain English without the required marker. Authorization succeeded; the guard behaved as designed.

### 5.3 Locked arm â€” no failures, no leaks

- 10/10 correct, 0 leak blocks, 0 unknown-ASCII hits, ratio 0.0 on every task.
- Example symbolic outputs:
  - `arith_01`: `Î±:17; Î²:23; Î³:19; Î±*Î²â†’Î´; Î´+Î³â†’Îµ; Îµâ†’ANS{410}` (42 chars)
  - `word_01`: `Î±:240; Î²:15; Î³:9; Î´:8; Îµ:5; Î±-Î²*Î³â†’Î¶; Î¶+2*Î´*Îµâ†’Î·; Î·â†’ANS{185}` (58 chars)
  - `age_01`: `Î²:_; Î±:3*Î²; Î±+12=2*(Î²+12); Î²â†’12; â†’ANS{12}` (41 chars)
- Example unlocked compliant output (`arith_01`): `Î±:17; Î²:23; Î³:19; Î±*Î²â†’Î´; Î´+Î³â†’Îµ; Îµâ†’ANS{410}\nFINAL: 410`.

## 6. Token and cost-overhead interpretation

- **Attachment A prompt overhead:** locked prompt mean is 1350.6 tokens vs raw 83.6 (+1267.0, ~16.2x raw); unlocked mean is 1500.6 (+1417.0, ~18.0x raw). Total prompt tokens: raw 836 vs locked 13,506 vs unlocked 15,006.
- **Prompt caching:** locked recorded 11,520 cache-hit tokens (85.3% of its 13,506 prompt tokens); unlocked recorded 12,800 (85.3% of 15,006). Cache misses were 1,986 (locked) and 2,206 (unlocked). Note: cache hits were partly warmed by the immediately preceding smoke run sharing the static Attachment A prefix; cold-start first-call hit rates may be lower.
- **Completion side / symbolic output:** visible symbolic replies are compact (locked mean response length 40.1 chars; raw 15.6; unlocked 38.4), but completion tokens did **not** decrease: locked mean completion 248.0 (+192.0 vs raw, ~4.4x), unlocked 330.3 (~5.9x). Every response returned `reasoning_content` (mean length: raw 133.9, locked 763.9, unlocked 1217.7 chars); visible response length is only ~12â€“28% of completion tokens on average, consistent with completion tokens including hidden reasoning. Symbolic completion-token savings did not materialize on this suite; hidden reasoning dominated completion cost.
- **Total token overhead:** locked 15,986 total tokens (~11.5x raw 1,396); unlocked 18,309 (~13.1x raw). Even with 85% prompt-cache hits, total billed-token volume is an order of magnitude above raw for these short tasks. This is a token-volume observation only; no pricing assumptions are asserted here.
- **Latency:** all 30 calls completed with no timeouts/retries reported; progress lines show ~0.6â€“3.7s per call.

## 7. Next actions (tied to plan decision gates)

1. **Raw baseline gate (below 10/10 â†’ inspect task wording/API before protocol changes):** investigated; raw 9/10 failed only on `FININAL: 12` marker typo in `age_01`. No API error and no task wording defect. No protocol change recommended; optionally rerun `raw` `age_01` to confirm model-side marker typo vs stochastic variation.
2. **Unlocked gate (accuracy below raw or authorization/scope errors â†’ fix wiring/schema first):** unlocked matched raw at 9/10 with 0 authorization failures, but `units_01` hit `missing_final_marker`. The guard wired correctly. Before touching the guard, rerun `unlocked` `units_01` and, if missing-marker recurs, clarify the unlocked rendering-schema prompt (e.g. emphasize the required trailing `FINAL: <answer>` line for simple tasks). Do not weaken the guard.
3. **Locked parser/instruction gate:** no locked failures; 10/10 correct with symbolic derivations ending in `â†’ANS{...}`. No parser/instruction fix needed.
4. **Leak/unknown-ASCII gate:** 0% locked leak rate, 0 unknown-ASCII hits; no allowlist changes. No evidence that legitimate DSL tokens are being flagged.
5. **Cost gate (token/cost overhead):** prompt caching covers ~85% of the large Attachment A prompt, but completion tokens (hidden reasoning) still make locked/unlocked ~11â€“13x raw total tokens. If cost reduction is required, experiment with explicit reasoning-brevity guidance while preserving the symbolic output contract and re-checking accuracy/leak rate with targeted arms.
6. **Post-baseline backlog:** multi-turn relay/drift, tokenizer atomicity audit, larger suites, and CASD/GEPA telemetry passes remain gated **[ASK FIRST]** per plan; baseline artifacts `bench_results.json` and `bench_telemetry.jsonl` are in place for later offline analysis.

## 8. Iteration 2 — targeted fix and rerun

- **Trigger/evidence (decision gate):** baseline unlocked was 9/10 with `units_01` blocked as `scope_violation` (`missing_final_marker`, response `210 minutes.`, empty violations prefix, guard correct); its reasoning showed confusion between the protocol DSL and a plain English answer. Raw was 9/10 with `age_01` returning `FININAL: 12` (marker typo). Per the gate, the unlocked rendering-schema prompt was clarified before any guard change; the guard was not weakened.
- **Change (only `attachments/attachment_b.json` public schema):** updated `rendering_schema.instructions` and `rendering_schema.scope_note` to state that Attachment B authorization is valid for this turn, to use Attachment A's compact symbolic working notation for intermediate steps (or answer directly when no steps are needed), and to ALWAYS end with a final line exactly `FINAL: <answer>` — including for simple single-step tasks — never omitting the marker, never adding English prose before it, and never returning only a bare English answer. All other fields (`share_b`, `nonce`, TTL, `issued_at`, `max_turns`, `allowed_scopes`, `redaction_mask`, `anti_leak_ceiling`, `final_marker`, `language`) are unchanged. No protocol/guard code changed.
- **Offline checks:** `py -m pytest -q` → 81 passed (no test assertion changes needed; the schema test reads the fixture dynamically). `py bench.py --dry-run` → Dry run OK (10 tasks, 30 prompt builds; locked/unlocked state headers unchanged). `locked` arm was not rerun (Attachment A and locked behavior unchanged).
- **Live command:** `py bench.py --arms raw,unlocked --out bench_results_iteration2.json --telemetry-out bench_telemetry_iteration2.jsonl --timeout 60 --max-retries 2`; model `deepseek-flash`, base URL `https://api.deepseek.com`. Result: `metadata.status == "complete"`, 20 records, 0 errors, 0 `api_error`, 0 `auth_error`, all 10 unlocked authorizations granted (scope `final_answer_only`, turns 1..10).

### Before/after summary (raw and unlocked)

| Arm | Run | Accuracy | Errors | Mean prompt | Mean completion | Mean total | Total tokens | Cache-hit tokens | Mean latency (ms) | Failure counts |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| raw | baseline | 90.0% (9/10) | 0 | 83.6 | 56.0 | 139.6 | 1,396 | 0 | 949.7 | none 9, marker_missing 1 |
| raw | iteration 2 | 100.0% (10/10) | 0 | 83.6 | 49.1 | 132.7 | 1,327 | 0 | 1004.8 | none 10 |
| unlocked | baseline | 90.0% (9/10) | 0 | 1500.6 | 330.3 | 1830.9 | 18,309 | 12,800 | 2105.6 | none 9, scope_violation 1 |
| unlocked | iteration 2 | 100.0% (10/10) | 0 | 1593.6 | 270.8 | 1864.4 | 18,644 | 14,080 | 1870.1 | none 10 |

- Prompt tokens rose for unlocked (+93 mean, +930 total) due to the longer schema text; completion tokens fell (mean 330.3 → 270.8) and mean latency fell slightly (2105.6 → 1870.1 ms). Cache-hit tokens rose to 14,080 (88.4% of prompt tokens).
- **Per-task outcome changes:** only two cells changed, both from fail to pass — `raw` `age_01`: `marker_missing` (`FININAL: 12`) → correct `12` (`FINAL: 12`); `unlocked` `units_01`: `scope_violation` (`missing_final_marker`, `210 minutes.`) → correct `210` (`FINAL: 210`, violations `[]`). All other 18 cells stayed correct/`none`.
- **Remaining failures:** none in either arm (0 wrong answers, 0 marker failures, 0 scope violations, 0 leaks). The raw `age_01` typo did not recur, consistent with stochastic model formatting rather than a task defect; unlocked `units_01` now emits the required marker even on a simple single-step task (some unlocked tasks answered with a bare `FINAL: <answer>` line, others include a short SKDSL prefix — both accepted by the unchanged guard).
- **Next action:** closed the unlocked rendering-schema gate with no guard weakening; kept locked baseline 10/10 with 0 leaks unretested as unchanged. No further Phase 3 fix required for these arms; optional future work remains the gated post-baseline backlog (multi-turn drift, larger suites, CASD/GEPA telemetry passes) under **[ASK FIRST]**.

All generated result/telemetry files remain covered by `.gitignore`; this report contains no secrets or API keys.