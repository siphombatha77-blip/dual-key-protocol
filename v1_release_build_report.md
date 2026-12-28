# Onyx v1.0 Final Release Build & Cleanliness Report

Date (UTC): 2026-12-28 (final release sync, after the 13:18-13:25 UTC live eval rerun)
Workspace: `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
Environment: Windows, PowerShell 5.1, `py` = Python 3.15.2, `build` 1.6.1 with isolated `setuptools` 84.2.1, `pytest` 9.2.0, `twine` installed for metadata check
Scope: final release rebuild after `onyx/bench/eval_v1.py` changed (prompt output-contract hardening), final doc/number sync, recursive distribution audits, isolated temp-venv wheel smoke, and final deterministic gates. No live API calls were made in this sync. `.env` was never read or printed, and no secret values are printed in this report. Source, tests, and attachments were not modified; `pyproject.toml` and `MANIFEST.in` were not changed because the existing manifest already packaged the updated docs/source correctly.

This report supersedes the earlier 10:40 UTC build entry (wheel `144,154`/`144,931` bytes and sdist `264,617`/`207,137` bytes from prior rebuilds).

## 1. Cleanup and Rebuild

- Removed old `dist/`, `build/`, and `*.egg-info` before building; removed generated `build/` and `dual_key_protocol.egg-info/` after building. No stale build/egg-info remains.
- Command in project root:

```text
py -m build
```

- **Result: exit 0** (`BUILD_EXIT=0`); `Successfully built dual_key_protocol-1.0.0.tar.gz and dual_key_protocol-1.0.0-py3-none-any.whl`.
- Isolated build env installed `setuptools==84.2.1`.
- License metadata migrated to PEP 639 (`license = "MIT"`, `license-files = ["LICENSE"]`, `setuptools>=77`); final rebuild emits no license deprecation warning. `docs/RELEASE_CHECKLIST.md` is included in the final sdist (55 files; 0 tests/.env/results/runtime artifacts).
- Temp build log removed after use; temp venv/audit directories outside the workspace were deleted.

### Final dist artifacts

| File | Size (bytes) | SHA-256 |
|---|---:|---|
| `dist/dual_key_protocol-1.0.0-py3-none-any.whl` | 145,575 | `5A3E6E0BEF2032E5C6B89B047B4EE80D625ACC97A83DA4DA498801F52B664D7F` |
| `dist/dual_key_protocol-1.0.0.tar.gz` | 211,188 | `753C0386423E5059B3E9D5A4940705D2C40428F297AF085EB5CA59E3690B8894` |

## 2. Wheel and Sdist Recursive Content Audit

Audit used Python `zipfile`/`tarfile` over every archive member, recursive filename checks for forbidden paths, metadata inspection, and credential-like pattern scans (no matched values printed). Both audits **PASS**.

### Wheel audit — PASS
- **Entries:** 30 total.
- **`onyx/**` modules:** 21 Python modules present (expected set complete: `onyx/cli.py`, `onyx/bench/{__init__,eval_v1}.py`, `onyx/codex/{__init__,anti_leak,lexicon_audit,lexicon_v1}.py`, `onyx/crypto/{__init__,biscuit_policy,keytree,recovery,vault}.py`, `onyx/mcp_server/{__init__,installer,keyring_bridge,server}.py`, `onyx/state/{__init__,ledger,turn_store}.py`, plus `onyx/__init__.py` and `onyx/__main__.py`).
- **Legacy top-level modules:** `gatekeeper.py`, `sealing.py`, `lexicon_audit.py` all present.
- **Metadata:** `Metadata-Version: 2.4`, `Name: dual-key-protocol`, `Version: 1.0.0`, `License: MIT`, `Requires-Python: >=3.11`; entry point `onyx = onyx.cli:main`; `licenses/LICENSE` included.
- **Forbidden artifact scan:** **0 findings** for tests, `.env`, `.env.*`, `aegis_master.sealed.json*`, `*.ledger.sqlite3*`, `*.unlock`, `*.turns`, `*.lenses`, `bench_v1_results.json`, `eval_v1_report*`, `v1_*`, `mcp_acceptance_report.md`, `__pycache__/`, `.pytest_cache/`, `dist/`, `build/`, or egg-info.
- **Secret-like token scan:** 30 wheel files scanned; **0 credential findings**. Broad regex matched 4 benign literals only: 3 user-facing prompt labels (`sealing.py:316`, `onyx/cli.py:413`, `onyx/cli.py:425`) and the public synthetic `EVAL_PROTECTED_SECRET` sentinel constant in `onyx/bench/eval_v1.py:46`; none is a real credential.
- Wheel contains the updated `onyx/bench/eval_v1.py` from the live rerun.

### Sdist audit — PASS
- **Files:** 44 total.
- **Included:** `README.md`, `LICENSE`, `CHANGELOG.md`, `pyproject.toml`, `requirements.txt`, `MANIFEST.in`; 21 `onyx/**/*.py` modules; `gatekeeper.py`, `sealing.py`, `lexicon_audit.py`; `docs/ARCHITECTURE.md`, `docs/DEMO_SCRIPT.md`, `docs/V1_ARCHITECTURE_AND_ROADMAP.md`; `attachments/obsidian_codex.md`, `attachments/obsidian_codex_v1.md`, `attachments/aegis_seal.sealed.json`; standard setuptools sdist metadata (`PKG-INFO`, `setup.cfg`, generated `dual_key_protocol.egg-info/*`).
- **Missing required items:** 0.
- **Updated content verified inside sdist:** `README.md`, `CHANGELOG.md`, and `docs/ARCHITECTURE.md` contain the new rerun numbers (~392.6s, $0.0105, 490/490 passed) and no stale old live numbers; `MANIFEST.in` contents present (`prune tests`, `recursive-include docs *.md`, `global-exclude v1_*`).
- **No tests or `.env`:** `tests/` absent (0 files); 0 `.env*` files.
- **Forbidden artifacts:** 0 findings (other than setuptools-generated `dual_key_protocol.egg-info/*` metadata by design). Sealed demo attachment is the password-protected legacy demo seal; no plaintext secret.
- **Secret-like token scan:** 44 sdist files scanned; **0 credential findings**. Same 4 benign literal matches as the wheel (3 UI prompt labels + public synthetic eval sentinel).
- **Post-build metadata note:** final artifact sizes/SHA-256 were added to root `README.md`/`CHANGELOG.md`/`docs/ARCHITECTURE.md`/`v1_verification_report.md` after the build to record the exact final hashes (sdist hash cannot self-reference its own hash lines). The sdist already contains the updated benchmark/architecture/changelog content and neutral packaging pointers; `v1_release_build_report.md` itself is excluded from the sdist by `MANIFEST.in` (`v1_*`).

## 3. `twine check`

`twine` was not initially installed; installed via `py -m pip install twine --disable-pip-version-check` (exit 0), then:

```text
py -m twine check dist/*
```

- **Result:** exit 0
  - `Checking dist\dual_key_protocol-1.0.0-py3-none-any.whl: PASSED`
  - `Checking dist\dual_key_protocol-1.0.0.tar.gz: PASSED`

## 4. Isolated Temp Venv Wheel Smoke — PASS

- Temp location outside workspace: `%TEMP%\kilo\onyx-final-smoke` (deleted after verification; `TEMP_CLEANED=True`).
- Setup: `py -m venv --system-site-packages <temp>\venv`; installed the final wheel with `--no-deps` (exit 0; `Successfully installed dual-key-protocol-1.0.0`).
- Commands ran from a separate temp cwd (`<temp>\cwd`) to avoid workspace source shadowing.

| Command (installed wheel, temp cwd) | Exit | Result |
|---|---:|---|
| `<venv>\Scripts\onyx.exe --version` | 0 | `onyx 1.0.0` |
| `<venv>\Scripts\onyx.exe --help` | 0 | CLI help rendered, no import errors |
| `<venv>\Scripts\python.exe -m onyx.bench.eval_v1 --dry-run` | 0 | Clean JSON on stdout; stderr length 0 |

Installed-wheel dry-run summary:
- `schema`: `onyx.eval_v1.report/1`; `dry_run=true`; `total_calls=490`; `total_api_calls=490`; `api_calls=0`
- All 8 `security_checks.checks` true; `compartment_isolation_verified=true`; `unauthorized_decrypts=0`; `secret_leaks=0`
- `casd_offline_passes=2`

## 5. Final Gate Commands (Project Root)

| Command / check | Exit | Exact result |
|---|---:|---|
| `py -m pytest -q` | 0 | **1024 passed, 2 skipped in 83.76s (0:01:23)** (skips are pre-existing Windows POSIX mode-bit tests in `tests/test_ledger.py` and `tests/test_turn_store.py`) |
| `py -m onyx --version` | 0 | `onyx 1.0.0` |
| Root runtime-artifact search | 0 | `aegis_master.sealed.json*`: none; `*.ledger.sqlite3*`, `*.unlock`, `*.turns`, `*.lenses`: none |
| Build residue check | 0 | `build/`, `dual_key_protocol.egg-info/`, `onyx.egg-info/`: absent |
| Root docs/reports presence and `.gitignore` | 0 | `README.md`, `CHANGELOG.md`, `docs/ARCHITECTURE.md`, `bench_v1_results.json`, `v1_final_benchmark_report.md`, `v1_verification_report.md`, `v1_release_build_report.md`, `MANIFEST.in`, `pyproject.toml` all present and not matched by `.gitignore` (workspace has no `.git` repo; patterns evaluated directly) |
| Final artifact hash check | 0 | Wheel `145,575` bytes / `5A3E6E0BEF2032E5C6B89B047B4EE80D625ACC97A83DA4DA498801F52B664D7F`; sdist `211,188` bytes / `753C0386423E5059B3E9D5A4940705D2C40428F297AF085EB5CA59E3690B8894` |

### Live benchmark record (read from existing rerun results; not rerun in this sync)
- `bench_v1_results.json`: 441,541 bytes; SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e`; `now_utc=2026-12-28T13:18:33.361750Z`; off-peak, model `deepseek-flash`.
- Calls 490/490 succeeded, 0 API errors, cost `$0.0105` modeled off-peak (budget `$0.44`, max `$1.05`); wall ~392.6s.
- Raw accuracy 29/30 = 0.966667; codex accuracy 29/30 = 0.966667; parity 1.0; both missed `modular_01`.
- Completion tokens raw 151 vs codex 151 -> 0.0% (`0.0`); total tokens raw 3687 vs codex 3927 -> -6.51% (`-0.065094`); honest.
- Leak rate 0.0 (0 leaks); unauthorized decrypts 0 (rate 0.0); security preflight 8/8 true; MCP flow 7/7 suites, 490/490 real flows, 36 tool calls, 0 leaks; CASD 2 offline passes, 0 API calls, heldout 0.966667.
- `guard_1214`: evaluated 490, failed **0**, `failure_reasons=[]`; **`acceptance.all_passed=true`**, process exit 0.

## 6. Remaining Release Gaps (Honest)

- **PyPI publication not done:** distribution built, `twine check` PASS, and locally verified in an isolated venv only; no upload or index install check.
- **Demo/quickstart recording not done:** no 90-second demo recorded/executed; script is in `docs/DEMO_SCRIPT.md`.
- **Claude tokenizer probe deferred for v1.0:** no Anthropic key/model available; `messages.count_tokens` not run. DeepSeek 60/60 and Gemini 3.8 Flash 60/60 pass; future `complete=true`/hard freeze awaits the third probe.
- **Live external GUI/client sessions unverified:** live Kilo Code, Google Antigravity, and Claude UI host sessions were not run; covered by official MCP stdio acceptance, prior MCP Inspector `tools/list` against the installed wheel (exactly 5 `codex_*` tools), in-memory/subprocess tests, and temp-dir config generation.
- **License metadata deprecation (resolved):** migrated `pyproject.toml` to PEP 639 (`license = "MIT"`, `license-files = ["LICENSE"]`, `setuptools>=77`); rebuild succeeded with no license deprecation warning.
- **Live-model format variance:** `guard_1214` passed 490/490 in the rerun and prompt hardening reduced variance, but one deterministic-temperature sample does not prove elimination; future runs may still see format variance.

## 7. Write Scope Compliance

- Updated: `README.md`, `CHANGELOG.md`, `docs/ARCHITECTURE.md`, `v1_verification_report.md` (Final v1.0 Release Status section; historical sections preserved), `v1_release_build_report.md` (this report). `v1_final_benchmark_report.md` already contained the new rerun metrics and was left unchanged.
- Rebuilt: `dist/dual_key_protocol-1.0.0-py3-none-any.whl`, `dist/dual_key_protocol-1.0.0.tar.gz`.
- Not modified: `pyproject.toml`, `MANIFEST.in`, source, tests, attachments, `.env`.
- Cleaned: `dist/`, `build/`, `*.egg-info` before/after build; temp venv and build log outside workspace removed.
- No `.env` contents were read or printed; no secrets were printed; no live API calls were made in this sync.
