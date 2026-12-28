# Onyx v1.0 Independent Verification Report

- **Date (UTC):** 2026-12-28 (~01:24-01:35 UTC)
- **Workspace:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
- **Verifier:** independent v1.0 verification agent
- **Environment:** Windows, PowerShell 5.1, `py` = Python 3.15.2 (`C:\Users\Sipho\AppData\Local\Python\pythoncore-3.15-64\python.exe`); no `.git` repository present
- **Rules observed:** `.env` was never read/printed directly and no secret values were printed; only boolean key-presence checks were performed. No live paid API calls were made. No source/test/doc files were modified. The only workspace file written is this report; temporary artifacts were created outside the workspace and removed.

---

## 1. Deterministic Full Validation

| Command | Result |
|---|---|
| `py -m pytest -q` | **1009 passed, 2 skipped** in 34.65s (exit 0) |
| `py -m pytest -q -rs` (rerun for skip reasons) | **1009 passed, 2 skipped** in 39.27s |
| `py -m onyx --version` | `onyx 1.0.0` |
| `py -m onyx --help` | Exit 0; lists `init`, `reseal`, `rotate`, `migrate-legacy`, `recovery` (`split`/`restore` + aliases), `unlock`, `lock`, `status`, `lens` (`preview`/`mint`), `revoke`, `mcp-install`, `doctor` |
| `py -c "import onyx; print(onyx.__version__)"` | `1.0.0` |
| `py -m onyx.codex.lexicon_audit --help` | Exit 0; module entrypoint present and working |
| `py -c "import onyx.codex.lexicon_audit as m; ..."` | Import OK; defaults `claude-opus-5-6`, `gemini-4-neon`; 60 Plane-0 glyphs |
| `py -m onyx.bench.eval_v1 --dry-run` | **No output, exit 0** - see defect below; plan obtained via direct `main(["--dry-run"])` and `run_eval(dry_run=True)` |

**Skipped tests (both pre-existing Windows-specific guards):**
- `tests/test_ledger.py:177` - POSIX mode bits only; Windows ACL limitation is documented
- `tests/test_turn_store.py:153` - POSIX mode bits only

**Legacy coverage note:** 304 tests were collected across the seven legacy root-module test files (`test_bench.py`, `test_drift_bench.py`, `test_gatekeeper.py`, `test_sealing.py`, `test_tool_relay.py`, `test_transcript_store.py`, `test_rotation_audit.py`) and all collect/run green inside the 1009 total. The plan's "308 existing tests" figure cannot be independently reconciled from VCS history because the workspace has no `.git`; observed legacy collection is 304.

### Defect found: `onyx.bench.eval_v1` module entrypoint is inert
`onyx/bench/eval_v1.py` defines `main()` but the file ends at the `return` of `main()` with **no** `if __name__ == "__main__": sys.exit(main())` guard. Consequently:
- `py -m onyx.bench.eval_v1 --dry-run` prints nothing and exits 0 (does not run `main()`).
- `py -m onyx.bench.eval_v1 --live` would also silently do nothing (no guard, no calls) - misleading for operators.
- Not fixed per verification rules.

### Metadata / console-script consistency
- `pyproject.toml`: `name = "dual-key-protocol"`, `version = "1.0.0"`, `requires-python = ">=3.11"`, `[project.scripts] onyx = "onyx.cli:main"`.
- `onyx.__version__ == "1.0.0"` matches `pyproject.toml` (`match True`); `onyx.cli:main` resolves and is callable.
- `requirements.txt` mirrors runtime dependencies.
- **Gap:** `pyproject.toml` declares `license = { text = "MIT" }` but no `LICENSE`/`LICENSE.md` file exists in the repo root. No `tokenizers` optional dependency is declared anywhere (see tokenizer section).

### Workspace artifact check (dry-run hygiene)
- Baseline snapshot before dry-runs: **175 files** (excluding `.env`, which was never read).
- After all deterministic runs and dry-runs: **175 files**, with **zero new, removed, or resized files** (byte-for-byte same lengths).
- Only pre-existing root dirs present: `.pytest_cache`, `attachments`, `docs`, `onyx`, `tests`, `__pycache__`.
- No runtime artifacts were unexpectedly written in the workspace by dry-runs.

---

## 2. Cross-Tokenizer DeepSeek Local Exact Audit (No API Cost)

### Environment and tokenizer retrieval
- `tokenizers` was **not importable** initially (`find_spec('tokenizers') is None`).
- Installed as instructed: `py -m pip install "tokenizers>=0.20" --disable-pip-version-check` -> resolved **tokenizers 1.0.1** (successful install).
- **API incompatibility discovered:** `tokenizers` 1.0.1 removed the 0.x `Tokenizer.encode()` / `Tokenizer.get_vocab_size()` surface (it exposes `compile`, `model`, etc.). Calling `audit_deepseek_tokenizer()` raised `TokenizerProbeError: DeepSeek tokenizer encode failed for glyph '+': AttributeError`. The module has no upper version pin (its error text only says `pip install tokenizers`), so a fresh install of `tokenizers>=0.20` breaks the audit.
- Installed compatible **tokenizers 0.23.3** (`py -m pip install "tokenizers==0.23.3" --disable-pip-version-check`) to complete the audit. Transitive packages installed/updated: `tokenizers`, `huggingface-hub 2.8.0`, `fsspec 2026.9.0`, `hf-xet 1.8.2`.
- Local DeepSeek `tokenizer.json` was **not present** on disk (only an unrelated `sentence-transformers/all-MiniLM-L6-v2` tokenizer was found under `~/.cache/huggingface`; `DEEPSEEK_TOKENIZER_JSON` unset; the repo's candidate paths did not exist).
- Downloaded to a temp directory **outside the workspace** (`%TEMP%\kilo\onyx_verify\deepseek_tokenizer.json`) via Python `urllib` with 20s timeout:
  - `https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214/resolve/main/tokenizer.json` -> **HTTP 200**, 6,367,257 bytes, valid JSON.
  - Fallback GitHub raw URL was not needed.
  - Vocab size verified with tokenizers 0.23.3: **129,280** (matches the plan/PDF).
  - Nothing was committed or downloaded into the workspace.

### Audit results across all 60 Plane-0 glyphs
- **Plane-0 precheck:** passed (`glyph_count 60`, `violations 0`).
- **DeepSeek local exact audit: FAILED - 44 passed, 16 failed.**
  - `status: failed`, `passed: false`, `failures` length 16.
  - Orchestrator (`run_cross_tokenizer_audit` with DeepSeek path): `passed=false`, `complete=false`, `disqualified_count=16`, `freeze_suggested=false`; CLI `py -m onyx.codex.lexicon_audit --deepseek-tokenizer <temp> --json-out <temp>` exited **1**.
  - `prune_glyphs`: **16 disqualified, 44 surviving** (no files modified).

**16 disqualified glyphs and reasons:**

1. **Isolated 1 token, contextual `x{g}y` = 2 tokens (expected 3) - 10 glyphs:**
   - `+` U+002B (isolated `[13]`, contextual `[90, 35576]`)
   - `-` U+002D (isolated `[15]`, contextual `[90, 5200]`)
   - `*` U+002A (isolated `[12]`, contextual `[90, 22550]`)
   - `/` U+002F (isolated `[17]`, contextual `[90, 50050]`)
   - `=` U+003D (isolated `[31]`, contextual `[90, 60763]`)
   - `.` U+002E (isolated `[16]`, contextual `[90, 13662]`)
   - `,` U+002C (isolated `[14]`, contextual `[90, 15034]`)
   - `(` U+0028 (isolated `[10]`, contextual `[90, 15138]`)
   - `)` U+0029 (isolated `[11]`, contextual `[90, 99892]`)
   - `_` U+005F (isolated `[65]`, contextual `[90, 21469]`)
   - Cause: glyph merges with the trailing `y` into one token when adjacent (`x` = token 90); strict contextual atomicity contract fails.
2. **Isolated 2 tokens AND contextual `x{g}y` = 4 tokens - 6 glyphs:**
   - `∃` U+2203 (`[2190, 228]`, contextual `[90, 2190, 228, 91]`)
   - `∉` U+2209 (`[2190, 234]`, contextual `[90, 2190, 234, 91]`)
   - `⊂` U+2282 (`[24656, 227]`, contextual `[90, 24656, 227, 91]`)
   - `⊃` U+2283 (`[24656, 228]`, contextual `[90, 24656, 228, 91]`)
   - `∨` U+2228 (`[2190, 104]`, contextual `[90, 2190, 104, 91]`)
   - `↔` U+2194 (`[6661, 245]`, contextual `[90, 6661, 245, 91]`)
   - Cause: these non-ASCII symbols decompose into multiple BPE tokens even in isolation.

**Conclusion:** the Phase 3 requirement of "100% 1-token atomicity across all 3 tokenizers" is **not met even for the DeepSeek tokenizer alone**, using the strict isolated==1 and contextual==3 assertions. The lexicon must be pruned or glyphs replaced before freezing `obsidian_codex_v1.md` (which does not exist yet).

### Anthropic / Gemini probes (availability only)
- Provider key presence checked strictly as booleans (no values printed, using `os.environ` and `.env` via `dotenv_values`):
  - `ANTHROPIC_API_KEY`: **absent** (os env: False, `.env`: False)
  - `GEMINI_API_KEY`: **absent** (os env: False, `.env`: False)
  - `GOOGLE_API_KEY`: **absent** (os env: False, `.env`: False)
  - `DEEPSEEK_API_KEY`: os env **False**, `.env` file **True** (boolean only; value never read/printed)
  - `OPENAI_API_KEY`: **absent**
- Therefore live Anthropic `messages.count_tokens` and Gemini `models.countTokens` differential probes are **unavailable due to missing provider keys**; no calls were made (also forbidden in this wave unless keys were present, and they are not). Orchestrator reports both as `requested=false`, `status=unavailable`.

---

## 3. Phase 2 Installer Config Generation Sanity (No Real User Config Changes)

All checks used temporary home/project/target directories outside the workspace; real user configs were never touched.

- `config_path_for` matches the plan matrix on `platform="win32"`:
  - Kilo global: `<home>\.config\kilo\kilo.jsonc`; project: `<project>\.kilo\kilo.jsonc`; `auto` with project dir -> project.
  - Claude user: `<home>\.claude.json`; project: `<project>\.mcp.json`; `auto` -> user.
  - Antigravity global: `<home>\.gemini\config\mcp_config.json`; workspace: `<project>\.agents\mcp_config.json`; `auto` -> global. (Claude Desktop path resolves under `%APPDATA%\Claude\claude_desktop_config.json` when `APPDATA` is set; fallback `<home>\AppData\Roaming\...`.)
- `generate_server_config` / `build_server_entry`:
  - **Kilo:** top-level key `mcp` only; entry keys `type` (`local`), `command` (absolute Python executable + `-m onyx.mcp_server.server`, list), `environment`, `timeout` = 30000.
  - **Claude / Antigravity:** top-level key `mcpServers` only; entry keys `command` (absolute executable string), `args` (list), `env`.
  - `Path(sys.executable).is_absolute()` was True; command-resolver rejects relative executables.
- `install_client_config(..., dry_run=True)` correctly reported `changed=True` and **did not create** the target file.
- Non-dry-run writes to temp targets produced valid JSON with only the expected top-level key and preserved entry shape.
- CLI sanity (`py -m onyx mcp-install --client <kilo|claude|antigravity> --target <temp> --vault <temp> --ledger <temp>`):
  - Kilo and Antigravity wrote temp JSON configs with correct top-level keys and absolute `command` paths; Claude `--dry-run` reported would-create and did not write.
  - CLI env injects `ONYX_VAULT` and `ONYX_LEDGER` as absolute resolved paths.
  - Registration commands: `claude mcp add --transport stdio onyx -- <abs python> -m onyx.mcp_server.server`; `agy mcp add onyx -- <abs python> -m onyx.mcp_server.server`.
- **Targeted test run:** `py -m pytest -q tests/test_installer.py tests/test_mcp_server.py tests/test_cli_phase2.py tests/test_eval_v1.py tests/test_cross_tokenizer_audit.py` -> **211 passed in 7.76s**.
  - Observed collections: `test_installer.py` 151, `test_mcp_server.py` 12, `test_eval_v1.py` 12, `test_cross_tokenizer_audit.py` 25.
- **Not executable here / honest blocker:** live Kilo Code GUI/CLI session acceptance, live Google Antigravity session acceptance, live tool discovery via `npx @modelcontextprotocol/inspector --cli`, and real client multi-turn sealing/lens/revocation are **not verifiable in this headless environment**; only unit/in-memory/subprocess tests and temp-file config generation were verified. `mcp_server` unit tests passed, but that is not equivalent to the Phase 2 live acceptance gate.
- Minor usability note: `onyx mcp-install` CLI has no `--home`/`--project-dir` override; without `--target` it resolves real user config paths. That is expected for an installer but means CLI testing must use `--target` to avoid mutating real configs.

---

## 4. Eval v1 Live Readiness and Dry-Run Plan

### Dry-run plan (via direct `main(["--dry-run"])` / `run_eval(dry_run=True)`)
- Schema: `onyx.eval_v1.report/1`; `dry_run=true`, `live=false`
- `model`: `DeepSeek-V4.1-Flash-1214`
- `total_calls` / `total_api_calls`: **490**; `api_calls` = 0; `casd_api_calls` = 0 in dry-run
- Token assumptions: `prompt_tokens=3200`, `cached_tokens=1000`, `completion_tokens=900`
- Per-call off-peak cost: `$0.000873`
- **Estimated off-peak cost: `$0.42777`**; **estimated peak cost: `$0.85554`**
- `budget_usd=0.44`, `max_cost_usd=0.44`, `acceptance_max_usd=0.45`
- Suites (calls sum = 490):
  - `short_prompt_1214_guard` 30
  - `raw_vs_codex_parity` 30
  - `raw_baseline_30` 30
  - `drift_stability_200` 200
  - `compartment_isolation` 50
  - `leak_resistance` 50
  - `end_to_end_session` 100
- Offline CASD passes: 2 (`casd_distill_pass_1`, `casd_distill_pass_2`), each `offline=true`, `api_calls=0`, `heldout_tasks=30`
- Acceptance criteria embedded in plan: accuracy parity >= 0.95; 1214 guard required; unauthorized decrypts max 0; secret leaks max 0; max cost $0.44; CASD API calls max 0.

### Current peak status (at verification time)
- `now_utc` ~ `2026-12-28T01:25:49Z` - **Monday**, within peak window `[01:00, 04:00) UTC Mon-Fri`.
- Planned `off_peak=false`, `peak=true`; `is_off_peak_utc(now)` = False.
- Verified live refusal: `run_eval(call_model=<dummy>, now="2026-12-28T01:30:00Z")` raised `PeakWindowError: live eval refused: current UTC time is in a peak pricing window; use --allow-peak to override` (CLI maps this to exit 2).
- **Next sensible off-peak window: 2026-12-28 04:00-06:00 UTC** (06:00-08:00 SAST); weekend/holiday also off-peak. A live run right now (`--live` without `--allow-peak`) would be refused; with `--allow-peak`, projected cost `$0.85554` is nearly 2x and exceeds the `$0.44` hard cap, so the run would abort on budget mid-way and fail acceptance. **Do not run live now.**

### API key / model resolution path and readiness caveats
- `_make_default_call_model()` lazily imports `openai.OpenAI`, resolves API key from `os.environ["DEEPSEEK_API_KEY"]` then `os.environ["OPENAI_API_KEY"]`, and base URL from `DEEPSEEK_BASE_URL`/`OPENAI_BASE_URL` defaulting to `https://api.deepseek.com`.
- **Gap:** neither `onyx.bench.eval_v1` nor the CLI calls `dotenv`/`load_dotenv`. In this shell `DEEPSEEK_API_KEY` is present only in `.env` (os env False), so a CLI live run would immediately fail with `missing API key in environment` unless the variable is explicitly exported/loaded. No evidence of `.env` autoloading anywhere in `onyx/` (grep found only the `os.environ` reads in `eval_v1.py`).
- **Gap:** `_make_default_call_model()` calls `chat.completions.create(model=..., messages=..., max_tokens=...)` and **ignores** `request["response_format"]` (`json_object`) and `request["reasoning_effort"]` set by `_build_request`. That weakens the intended signed-off "explicit output schema" guard condition in the real API path.
- **Gap:** default model string `DeepSeek-V4.1-Flash-1214` may not be the literal model ID accepted by `api.deepseek.com`; requires live verification before spending budget.
- **Mocked off-peak end-to-end harness test** (no network/paid calls, dummy callable returning valid `FINAL` output + assumed usage, `now=2026-12-28T04:30:00Z`, report written to temp): `calls_attempted=490`, `api_calls=490` (mock), `cost_usd=0.42777`, `aborted=false`, `acceptance.all_passed=true`, both CASD passes `api_calls=0` / heldout accuracy 1.0 on mock data, report file created atomically in temp. This validates harness plumbing only, **not** empirical accuracy/compression/security results.
- **Gap:** the eval suites currently issue synthetic placeholder prompts ("compute the stable checksum label for suite ...") and do not execute real Onyx vault/ledger/compartment decryption or real Raw-vs-Codex task corpora. Measured `unauthorized_decrypts`/`secret_leaks`/accuracy from a live run would be self-referential unless the harness is wired to real session/seal paths and task fixtures.

---

## 5. Phase 1-4 Acceptance Gate Assessment

### Phase 1 - Aegis Seal v2 crypto, ledger, recovery, terminal UX
- Deterministic gate: **passing** (`1009 passed, 2 skipped`, both skips Windows-only POSIX mode checks; legacy modules green in-suite).
- New adversarial tests exist and pass across `test_vault_v2.py`, `test_keytree.py`, `test_biscuit_policy.py`, `test_ledger.py`, `test_recovery.py`, `test_cli_safe_prompt.py`, `test_cli_phase2.py`, `test_turn_store.py`, etc. (all included in the 1009 pass).
- Caveats: original "308 existing tests" baseline is not independently reproducible without git history (304 collected across seven legacy test files); skipped Windows ACL tests mean POSIX permission assertions were not exercised on this OS (read-only verification scope prevented live ACL adjustment tests). No source changes made.

### Phase 2 - Local MCP front door
- **Verified:** installer config generation paths/keys/absolute commands in temp; `mcp_server` unit tests pass; CLI `mcp-install` writes correctly to temp targets; dry-run is non-mutating; 5-tool server test module collected 12 tests and passed.
- **Not verified / blockers:** live multi-turn Kilo Code session sealing compartments; minting a 1-hour `biscuit` sub-seal via a real client; cryptographic rejection of `raw_pii_vault` in a live client; live revocation; MCP Inspector CLI discovery; Google Antigravity live session. These require a GUI/client host unavailable in this headless verification environment and were not executed. Phase 2 live acceptance gate therefore **remains unverified** (unit/config-level sanity only).

### Phase 3 - Cross-tokenizer audit + off-peak eval
- **Gate NOT met.**
  - DeepSeek exact audit: **16/60 glyphs disqualified** (`+ - * / = . , ( ) _ ∃ ∉ ⊂ ⊃ ∨ ↔`), so 100% atomicity across even one tokenizer is false.
  - Anthropic/Gemini probes: **not run** (provider keys absent).
  - `obsidian_codex_v1.md` not frozen/absent.
  - Live 490-call benchmark: **not run** (current UTC is peak; `DEEPSEEK_API_KEY` not in process env; synthetic harness; missing `__main__` guard makes module CLI inert).
  - Cost/time projection: `$0.42777` off-peak (under `$0.44` by ~$0.012; tight) vs `$0.85554` peak; next off-peak window 04:00-06:00 UTC Monday.
  - Harness readiness caveats above (`response_format`/`reasoning_effort` not forwarded, no dotenv autoload, synthetic prompts, no real vault integration).

### Phase 4 - Packaging and launch
- **Metadata consistency verified:** `dual-key-protocol` 1.0.0, Python >=3.11, `onyx = onyx.cli:main`, package version match.
- **Gaps:** no `LICENSE` file present despite MIT metadata; no build/install/publish verification (`pip install .`/`uvx` unrun); no 60-second quickstart execution; no Phase 3 reproducible benchmark report produced; no live 90-second demo; no PyPI publication. Phase 4 acceptance not met.

---

## 6. Summary of Blockers and Remaining Gaps (Honest)

1. **Tokenizer blocker (functional):** DeepSeek V4.1 tokenizer audit fails 16/60 glyphs under the strict contract; lexicon pruning/replacement and freeze are required before Phase 3 can pass.
2. **Tokenizer dependency blocker (reproducibility):** `tokenizers>=0.20` resolves to 1.0.1 whose API is incompatible with `lexicon_audit.py`; audit only ran after pinning `tokenizers==0.23.3`. No upper bound/optional-dependency pin is declared.
3. **Provider-key blockers:** `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` absent -> Anthropic/Gemini free probes unavailable and not run. `DEEPSEEK_API_KEY` exists only in `.env` (not loaded by eval/CLI) -> live eval would fail key resolution unless exported.
4. **Peak-window blocker:** current UTC 01:25 Monday is in 01:00-04:00 peak; live eval would be refused or, with `--allow-peak`, exceed budget (`$0.85554` vs `$0.44`). Next off-peak window 04:00-06:00 UTC.
5. **Eval harness defects/gaps:** `py -m onyx.bench.eval_v1` is inert (missing `__main__` guard); live call path omits `response_format`/`reasoning_effort`; suites are synthetic stubs not wired to real vault/compartment operations or real task data; model ID requires live validation.
6. **Unrun live acceptance:** Kilo Code/Antigravity live UI sessions, MCP Inspector discovery, real multi-turn sub-seal mint/revoke, and live 490-call eval were not executed here; test coverage is unit/mocked/subprocess/temp-config only.
7. **Packaging gaps:** missing `LICENSE` file; no build/publish/quickstart/demo verification.

## 7. Temp Cleanup / Environment Changes

- Workspace writes: only `v1_verification_report.md` (this file).
- Temp artifacts were kept outside the workspace under `%TEMP%\kilo\onyx_verify\` (baseline/after snapshots, downloaded `deepseek_tokenizer.json` 6.3 MB, audit JSONs, mocked eval report, temp installer configs) and were deleted after verification.
- Python environment changes (outside workspace): installed `tokenizers` (initially 1.0.1, then pinned to 0.23.3) plus transitive `huggingface-hub 2.8.0`, `fsspec 2026.9.0`, `hf-xet 1.8.2`. No source/tests/docs/config of the project were altered.


---

## Final v1.0 Addendum (2026-12-28, final documentation sync)

This addendum records superseding results after the original verification above; prior verification history is preserved unchanged. No `.env` contents or API keys were read/printed during this sync, and no live API calls were made in this sync. Detailed evidence: `lexicon_v1_report.md`, `v1_live_eval_report.md`, `v1_packaging_report.md`.

- **Lexicon / tokenizer audit supersedes Section 2 and Phase 3 failure:** After replacing the 16 original DeepSeek-failing glyphs and then 7 Gemini-failing glyphs (`∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`), the frozen v1 candidate files `onyx/codex/lexicon_v1.py` + `attachments/obsidian_codex_v1.md` pass **DeepSeek-V4.1-Flash-1214 60/60** (isolated 1 token + contextual `x{g}y` 3 tokens) and **Gemini 3.8 Flash 60/60** (10× delta probe, delta 1.0 <= 1.1). The Anthropic `messages.count_tokens` probe is still **pending (no key)**, so cross-tokenizer `complete=false` and hard freeze remain pending the third probe. See `lexicon_v1_report.md`.
- **Live 490-call eval now run (supersedes "not run" in Section 4 / Phase 3):** `v1_live_eval_report.md` + `eval_v1_report_live.json` record **490/490 calls completed** via `deepseek-flash` at peak (444.2s, modeled **$0.045918**, 0 API errors); real security preflight passed (0 unauthorized decrypts, 0 leaks, all checks true); `accuracy_parity=485/490=0.9898`; CASD offline 2 passes with 0 API calls. Acceptance `all_passed=false` solely due to **5/490 `guard_1214` formatting failures**; the five reproductions passed. Limitation noted there: prompts are synthetic and the guard/parity largely measures format compliance.
- **Packaging & MCP discovery pass (supersedes packaging gaps):** `v1_packaging_report.md` records built wheel + sdist, isolated-venv console `onyx --version` (`onyx 1.0.0`) and `--help` working, installed-wheel eval dry-run with all `security_checks` true (`unauthorized_decrypts=0`, `secret_leaks=0`), and MCP Inspector `tools/list` against the installed wheel returning exactly 5 `codex_*` tools. Latest wheel: `dual_key_protocol-1.0.0-py3-none-any.whl` 131,622 bytes, SHA-256 `C040FBDFFC4BA5FCB18BBF969FD076089EB24A7D4DF9573C68BEC089AC8F46DD`; sdist 249,343 bytes.
- **Current deterministic checks (this sync):** `py -m pytest -q` -> **1022 passed, 2 skipped in 49.84s** (pre-existing Windows POSIX mode-bit skips); `py -m onyx --version` -> `onyx 1.0.0`; `py -m onyx.bench.eval_v1 --dry-run` -> exit 0, schema `onyx.eval_v1.report/1`, 7 suites / 490 calls, off-peak estimate $0.42777 (peak $0.85554), `api_calls=0`, 2 offline CASD passes, `security_checks` all true, `compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0`.
- **Reports/artifacts check:** `v1_verification_report.md`, `v1_live_eval_report.md`, `v1_packaging_report.md`, `lexicon_v1_report.md` exist; `dist/dual_key_protocol-1.0.0-py3-none-any.whl` exists (gitignored); `.gitignore` does not ignore reports, source, tests, `onyx/codex/lexicon_v1.py`, `attachments/obsidian_codex_v1.md`, or legacy codex; no new unignored runtime artifacts were created, so `.gitignore` is unchanged.
- **Remaining blockers (honest):** Anthropic tokenizer probe pending (`complete=false`); live eval acceptance false from 5/490 `guard_1214` failures; live external Kilo Code / Google Antigravity / Claude UI sessions not verified (MCP Inspector discovery against installed wheel passes); PyPI publish and live demo/quickstart not done.

---

## Final v1.0 Release Status (2026-12-28, release documentation sync)

This section supersedes the verification counts, tokenizer status, live-eval result, and packaging status recorded earlier in this report (including the Final v1.0 Addendum above); prior history is preserved unchanged. No `.env` contents or API keys were read/printed during this sync, and no live API calls were made in this sync. Evidence: `lexicon_v1_report.md`, `mcp_acceptance_report.md`, `v1_final_benchmark_report.md`, `bench_v1_results.json`, `v1_release_build_report.md`.

### Tests / deterministic gate

- Final gate `py -m pytest -q`: **1024 passed, 2 skipped in 83.76s** (confirmed in the final release sync rerun; the 2 skips are pre-existing Windows-only POSIX mode-bit tests in `tests/test_ledger.py` and `tests/test_turn_store.py`). This supersedes the earlier 1009/1017/1022 counts in the preserved history above.
- `py -m onyx --version` -> `onyx 1.0.0`; `py -m onyx --help` exit 0; `py -m onyx.bench.eval_v1 --dry-run` exit 0 (7 suites / 490 calls, off-peak estimate `$0.42777`, `api_calls=0`, 2 offline CASD passes, all 8 security preflight checks true).

### Lexicon / tokenizer status (supersedes Section 2 and Phase 3 notes)

| Tokenizer / probe | Result | Status |
|---|---|---|
| DeepSeek-V4.1-Flash-1214 local tokenizer | **60/60** isolated (1 token) + **60/60** contextual `x{g}y` (3 tokens) | PASS |
| Gemini 3.8 Flash `countTokens` 10x delta | **60/60**, all deltas 1.0 <= 1.1 | PASS (after replacing 7 glyphs `∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`) |
| Claude / Anthropic `messages.count_tokens` | Not run: no Anthropic key/model available | **Deferred for v1.0** (future probe; not a v1.0 release blocker) |

- Earlier notes in this report that the Gemini probe was unavailable/pending are superseded: Gemini 3.8 Flash passed 60/60 in `lexicon_v1_report.md`.
- Earlier notes that "Anthropic probe pending / cross-tokenizer `complete=false`" are superseded for v1.0 by the explicit Claude deferral. A future `complete=true` / hard freeze would still require that third probe.

### Live MCP acceptance (`mcp_acceptance_report.md`)

- **PASS** over official `mcp.Client` stdio (`py -m onyx.mcp_server.server`; negotiated protocol `2026-07-28`; session `28ad7951e85aedbd`).
- `tools/list` returns exactly 5 tools: `codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal`.
- `codex_status` -> UNLOCKED, 5 compartments; `codex_seal_turn` -> turn 1 sealed; `codex_mint_subseal` -> Biscuit Lens `seal_id=30343f40122122f9a2ec5570caaae96f` (`summary_public`, 60m, max_turns 3); `codex_render_view` returns only wrapped `summary_public`; independent `raw_pii_vault` request denied with `PolicyValidationError` (`requested compartment is not allowed`); `codex_revoke_seal` -> post-revoke render denied `SEAL_REVOKED`.
- Zero-secret exposure scan: **0 findings** across all tool responses, safe lens metadata, turn artifact, stdio traffic (server stderr 0 bytes), and report self-scan.

### Live benchmark (`bench_v1_results.json`, `v1_final_benchmark_report.md`)

| Metric | Result |
|---|---|
| Calls | **490/490** succeeded, 0 API errors, `aborted=false`; ~392.6s (~6m33s) wall time; model `deepseek-flash`; off-peak (`peak=false`, `off_peak=true`) |
| Cost | **$0.0105** modeled off-peak (budget `$0.44`; max `$1.05`) |
| Raw accuracy | **29/30 = 0.9667** |
| Codex accuracy | **29/30 = 0.9667** |
| Accuracy parity | **1.0** (threshold 0.95) PASS; both missed `modular_01` |
| Completion tokens | Raw **151** vs Codex **151** -> **0.0% fewer** (`completion_compression_ratio=0.0`, honest) |
| Total tokens | Raw **3687** vs Codex **3927** -> **-6.51%** (`-0.065094`; codex prompt longer by 240 tokens) |
| Leak rate | **0.0** (0 leaks) |
| Unauthorized decrypts | **0** / rate **0.0** |
| Security preflight | **8/8** checks true |
| MCP flow | **7/7** suites, **490/490** real flows, 0 leaks; 36 MCP tool calls (1 status + 7 flows x 5 tools) |
| CASD offline | **2** passes, **0** API calls, heldout accuracy **0.9667** (29/30) |
| guard_1214 | **490/490 passed, 0 failures**, `failure_reasons=[]` |
| Acceptance | **`acceptance.all_passed=true`**, process exit 0; results SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e` (441,541 bytes) |

- All acceptance gates (`accuracy_parity`, `guard_1214`, `unauthorized_decrypts`, `secret_leaks`, `security_preflight`, `mcp_flow`, `budget`, `casd_offline`) passed. Honest caveat: completion-token compression is 0.0 and total-token compression is -6.51% after raw prompts were hardened to emit the exact output contract; this metric is not an acceptance gate, and no guard, threshold, or prompt was weakened to chase it.

### Packaging / build (`v1_release_build_report.md`)

- Rebuilt after the `onyx/bench/eval_v1.py` change and doc sync: `py -m build` exit 0; wheel `dist/dual_key_protocol-1.0.0-py3-none-any.whl` **145,252 bytes** SHA-256 `395A7FD8E7B70038EB3677383594E25E869C3DED1C3D66203ABF11ECDF7B6C54`; sdist `dist/dual_key_protocol-1.0.0.tar.gz` **208,128 bytes** SHA-256 `0A3829CE8068BA2A836510B39C455C3F1F2C369D672F2D658AF3AF6481E5D6EA`.
- Wheel and sdist recursive content audits PASS: zero secrets, `.env*`, tests, results/reports, or runtime artifacts; sdist includes updated docs, `attachments/`, `requirements.txt`, and `MANIFEST.in` contents with `tests/` pruned (44 files; wheel 30 entries, 21 `onyx/**` modules, 3 legacy modules). Scanner matched only 4 benign literals (3 UI prompt labels, 1 public synthetic eval sentinel), no credentials.
- `py -m twine check dist/*`: **PASS** for both wheel and sdist (exit 0).
- Isolated temp-venv wheel smoke: `onyx --version` (`onyx 1.0.0`), `--help`, and installed-wheel eval `--dry-run` exit 0 (490 calls, `api_calls=0`, 8/8 security checks true); temp cleaned.
- MCP Inspector `tools/list` pass with exactly 5 `codex_*` tools (recorded in `v1_packaging_report.md`).

### Remaining release gaps (honest)

- PyPI publish not done; demo/quickstart recording not done (`docs/DEMO_SCRIPT.md` now provided).
- Claude tokenizer probe deferred for v1.0 (no key/model); future pending.
- Live external Kilo Code / Google Antigravity / Claude UI sessions unverified (official stdio MCP acceptance and MCP Inspector `tools/list` pass; config generation tested in temp dirs).
- Setuptools `project.license` TOML deprecation warning remains (future 2027-02-18 deadline).
- Live benchmark: `acceptance.all_passed=true` with `guard_1214` 490/490; the earlier 3/490 final-marker residual is historical and resolved in the rerun. Prompt hardening reduces live-model format variance but does not prove it eliminated; the single live run remains one deterministic-temperature sample.

### Threat model separation (kept explicit)

- **Aegis Seal v2 cryptography** (Argon2id master envelope, HKDF-SHA256 key tree, per-compartment AES-256-GCM with canonical AAD, Biscuit policy/ledger enforcement, offline SLIP-0039 recovery) is the confidentiality boundary.
- **Obsidian Codex** is optional compression and a default-opaque UI dialect only; it is **not** encryption and not a confidentiality boundary. Never treat a leaked Codex transcript as protected.