# Onyx v1.0 Packaging & MCP Discovery Verification Report

Date: 2026-12-28 (UTC)
Workspace: `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
Host: Windows, `py` = Python 3.15.2, `pip` 26.2.2
Scope: packaging verification only. No source, tests, docs, or `.env` contents were modified or read in this task (only `pyproject.toml`, `requirements.txt`, `README.md`, the build plan, `.gitignore`, and source references needed to identify the packaging failure were inspected). Temp venv/files were created outside the workspace and cleaned after capture.

## Result Summary

| Check | Result |
|---|---|
| Distribution build (`py -m build`) | **PASS** — wheel and sdist rebuilt with legacy modules included (see Section 6) |
| Wheel metadata/contents | **PASS** — includes `gatekeeper.py`, `sealing.py`, `lexicon_audit.py`, `onyx/**`, metadata, console script (see Section 6) |
| Wheel install (`pip install --no-deps`) | **PASS** — installed into isolated temp venv |
| Installed console script / `python -m onyx` | **PASS (after fix)** — `onyx 1.0.0`, `--help`, `doctor --help`, `status --help`, `python -m onyx --version`, `onyx.codex.lexicon_audit --help` all exit 0 (see Section 6) |
| Installed `onyx.bench.eval_v1 --dry-run` | **PASS (after fix)** — exits 0, 490 calls / $0.42777, all `security_checks` true, `compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0` (see Section 6) |
| MCP Inspector `tools/list` (exact `py` from temp cwd) | **BLOCKED (pre-fix)** — system `py` has no `onyx` installed; `ModuleNotFoundError: No module named 'onyx'` |
| MCP Inspector `tools/list` (installed wheel venv) | **PASS (after fix)** — installed wheel server returns exactly five `codex_*` tools, clean stdout JSON, empty stderr (see Section 6) |
| MCP Inspector `tools/list` (source via `PYTHONPATH` workaround) | **PASS** — exactly five `codex_*` tools, no secrets on stdout/stderr |

**Packaging conclusion:** build and metadata generation succeed, and the wheel installs, but the installed distribution is **not runnable** because `pyproject.toml` packages only `onyx*` while `onyx/cli.py`, `onyx/codex/anti_leak.py`, `onyx/codex/lexicon_audit.py`, and lazily `onyx/crypto/biscuit_policy.py` import legacy root modules (`sealing`, `gatekeeper`, `lexicon_audit`) that are outside the `onyx` package and not included in the wheel or sdist. Per task instructions, source was not fixed.

**Update (follow-up fix):** Resolved by adding `py-modules = ["gatekeeper", "sealing", "lexicon_audit"]` under `[tool.setuptools]` in `pyproject.toml`. The rebuilt wheel is self-contained; all installed-wheel CLI, eval dry-run, and MCP Inspector checks now pass. See Section 6. The original failure analysis below is retained for history.

## 1. Build

### Commands and results

1. `py -m build --version` initially failed: `No module named build`.
2. Installed build tool: `py -m pip install build --disable-pip-version-check`
   - Installed `build==1.6.1`, `pyproject_hooks==1.3.3` (exit 0).
3. `py -m build` in project root: **exit 0**
   - Isolated build environment used `setuptools==84.2.1`.
   - Built `dual_key_protocol-1.0.0.tar.gz` and `dual_key_protocol-1.0.0-py3-none-any.whl`.
   - Non-fatal setuptools warning: `project.license` as a TOML table is deprecated; use an SPDX string/`license-files` (future setuptools compatibility issue).

### Dist artifacts

| File | Size | SHA-256 |
|---|---:|---|
| `dual_key_protocol-1.0.0-py3-none-any.whl` | 109,828 bytes | `EA5E924A2C954D48A2BDD607793B98E8AF65C85112B52D43C1C7D9ED5D1BD34D` |
| `dual_key_protocol-1.0.0.tar.gz` | 229,105 bytes | `7D4EB55CB6B9A96483D3BD46042D17DEE38ACB962A73E01304755DED4FEF9BD2` |

The non-gitignored `dual_key_protocol.egg-info/` build directory was removed after verification. `dist/` was left in place (gitignored).

### Wheel contents summary

- 21 Python source files under `onyx/` covering all expected modules:
  - `onyx/__init__.py`, `onyx/__main__.py`, `onyx/cli.py`
  - `onyx/bench/{__init__,eval_v1}.py`
  - `onyx/codex/{__init__,anti_leak,lexicon_audit,lexicon_v1}.py`
  - `onyx/crypto/{__init__,biscuit_policy,keytree,recovery,vault}.py`
  - `onyx/mcp_server/{__init__,installer,keyring_bridge,server}.py`
  - `onyx/state/{__init__,ledger,turn_store}.py`
- `dual_key_protocol-1.0.0.dist-info/`: `METADATA`, `WHEEL`, `entry_points.txt`, `top_level.txt`, `RECORD`, `licenses/LICENSE`.
- **No** `tests/`, `.env`, keys, secrets, `__pycache__/`, or `.pyc` entries in the wheel.
- `entry_points.txt`: `[console_scripts] onyx = onyx.cli:main` — confirmed.
- `top_level.txt`: `onyx`.

### Wheel `METADATA` inspection

- `Metadata-Version: 2.4`
- `Name: dual-key-protocol`
- `Version: 1.0.0`
- `Summary: Onyx: PGP & Programmable View Keys for AI Sessions (Obsidian Codex + Aegis Seal)`
- `License: MIT`
- `License-File: LICENSE` (`licenses/LICENSE` present)
- `Requires-Python: >=3.11`
- `Requires-Dist`:
  - `openai<3,>=1.30`
  - `python-dotenv<2,>=1.0`
  - `pytest<10,>=8.0`
  - `cryptography>=42`
  - `argon2-cffi>=23.1`
  - `biscuit-python>=0.4.0`
  - `shamir-mnemonic>=0.3.0`
  - `mcp>=2.3.0`
  - `keyring>=25`
- Long description is the README markdown.

### Sdist contents summary

Included: `LICENSE`, `PKG-INFO`, `README.md`, `pyproject.toml`, `setup.cfg`, all `onyx/**/*.py` package source, egg-info metadata files, and `tests/test_*.py`.

Not included:
- Legacy root modules required at runtime by packaged modules: `sealing.py`, `gatekeeper.py`, `lexicon_audit.py`, and other historical root modules (`bench.py`, `drift_bench.py`, `tool_relay.py`, `rotation_audit.py`).
- `docs/`, `attachments/`, `requirements.txt`, and `tests/conftest.py`.

The omission of the legacy root modules is the direct cause of the installed-wheel runtime failure.

## 2. Isolated Wheel Install and Runtime Check

### Setup

- Temp location outside workspace: `%TEMP%\kilo\onyx-pkg-verify` (created, used, then deleted).
- `py -m venv --system-site-packages <temp>\venv`
- `<venv>\Scripts\python.exe -m pip install --no-deps --disable-pip-version-check <workspace>\dist\dual_key_protocol-1.0.0-py3-none-any.whl`
  - **Exit 0**: `Successfully installed dual-key-protocol-1.0.0`
- Commands were run from a separate temp cwd (`<temp>\cwd`) to avoid workspace source shadowing.

### Import path check

- `import onyx` succeeded from:
  - `<temp>\venv\Lib\site-packages\onyx\__init__.py`
  - `onyx.__version__ == 1.0.0`
- This confirms imports resolve to the isolated venv site-packages, not the workspace.

### Console script / CLI checks

All failed with the same import error:

| Command (from temp cwd) | Exit | Result |
|---|---:|---|
| `<venv>\Scripts\onyx.exe --version` | 1 | `ModuleNotFoundError: No module named 'sealing'` |
| `<venv>\Scripts\onyx.exe --help` | 1 | `ModuleNotFoundError: No module named 'sealing'` |
| `<venv>\Scripts\onyx.exe doctor --help` | 1 | `ModuleNotFoundError: No module named 'sealing'` |
| `<venv>\Scripts\onyx.exe status --help` | 1 | `ModuleNotFoundError: No module named 'sealing'` |
| `<venv>\Scripts\python.exe -m onyx --version` | 1 | `ModuleNotFoundError: No module named 'sealing'` |

Exact failure location from stderr/stdout:

```text
File "<temp>\venv\Lib\site-packages\onyx\cli.py", line 20, in <module>
    import sealing
ModuleNotFoundError: No module named 'sealing'
```

Root-cause references observed in source:
- `onyx/cli.py:20` — `import sealing` (also used at `onyx/cli.py:166`, `onyx/cli.py:1710`)
- `onyx/codex/anti_leak.py:20-21` — `import gatekeeper`, `import lexicon_audit`
- `onyx/codex/lexicon_audit.py:40` — `import lexicon_audit`
- `onyx/crypto/biscuit_policy.py:887,912` — lazy `import sealing`

Because `pyproject.toml` uses `[tool.setuptools.packages.find] include = ["onyx*"]`, none of these top-level legacy modules are packaged.

### `eval_v1 --dry-run` from installed wheel

Command:

```powershell
<venv>\Scripts\python.exe -m onyx.bench.eval_v1 --dry-run
```

- **Exit 0**
- Plan values confirmed:
  - Schema `onyx.eval_v1.report/1`
  - `total_calls: 490`, 7 suites: `30 + 30 + 30 + 200 + 50 + 50 + 100`
  - `estimated_off_peak_cost_usd: 0.42777`
  - `estimated_peak_cost_usd: 0.85554`
  - `api_calls: 0`, `casd_api_calls: 0`
  - Two offline CASD passes with 30 held-out tasks each
  - `off_peak: false`, `peak: true` at run time
- **Anomaly:** the dry-run's `security_checks.checks` all reported `false` (`seal_turn`, `authorized_open`, `compartment_isolation`, `aad_turn_tamper_rejected`, `aad_sym_tamper_rejected`, `no_secret_in_envelopes`, `turn_store_roundtrip`, `untrusted_wrap`) and `unauthorized_decrypts: 1`. This is consistent with the packaged runtime's missing legacy imports and means the dry-run security check block is not clean from the wheel.

Temp venv and all captured temp files were deleted after verification.

## 3. MCP Discovery Check

### Tooling

- `node --version`: `v24.11.1`
- `npx --version`: `11.6.2`
- Inspector resolved via `npx -y @modelcontextprotocol/inspector`: version `2.13.0`
- CLI syntax verified with `npx -y @modelcontextprotocol/inspector --cli --help`; used:
  - `npx -y @modelcontextprotocol/inspector --cli --method tools/list --connect-timeout 15000 -- <command>`
  - Each attempt ran from temp cwd with a 120s wall-clock timeout.

### Attempt A — exact requested command (`py -m onyx.mcp_server.server`) from temp cwd

- Result: **blocked**
- Server stderr: `C:\Users\Sipho\AppData\Local\Python\pythoncore-3.15-64\python.exe: Error while finding module specification for 'onyx.mcp_server.server' (ModuleNotFoundError: No module named 'onyx')`
- Inspector stderr: `{"error":{"code":"error","message":"Connection closed"}}`
- Cause: system `py` does not have the `onyx` package installed, and the temp cwd intentionally avoids workspace source shadowing.

### Attempt B — installed wheel venv (`<venv>\Scripts\python.exe -m onyx.mcp_server.server`) from temp cwd

- Result: **fail**
- Server stderr:

```text
File "<temp>\venv\Lib\site-packages\onyx\mcp_server\server.py", line 76, in <module>
    from onyx.codex import anti_leak
File "<temp>\venv\Lib\site-packages\onyx\codex\anti_leak.py", line 20, in <module>
    import gatekeeper as _gatekeeper
ModuleNotFoundError: No module named 'gatekeeper'
```

- Inspector stderr: `{"error":{"code":"error","message":"Connection closed"}}`
- Confirms the packaging gap also breaks the installed MCP server.

### Attempt C — source-path workaround (diagnostic only)

- Command: `py -m onyx.mcp_server.server` from temp cwd with Inspector `-e PYTHONPATH=<workspace>` (so source, not installed wheel, is importable).
- Result: **success** (`--format json`, stdout JSON only, stderr empty).
- Exactly five tools discovered, all `codex_*`:

1. `codex_status`
2. `codex_seal_turn`
3. `codex_render_view`
4. `codex_mint_subseal`
5. `codex_revoke_seal`

- Tool schemas contain only expected typed parameters (`session_id`, `symbolic_payload`, `compartments`, `turn_index`, `subseal_ref`, `ttl_minutes`, `max_turns`, `mode`, `seal_id`, `reason`); no passphrase/raw-key parameters.
- Captured stdout/stderr contained no key or passphrase values (stderr was empty).
- Note: this validates the source-tree MCP surface only; it does **not** validate the published wheel, which fails as shown in Attempt B.

## 4. Remaining Gaps (Honest)

- **Broken wheel/sdist runtime (RESOLVED in follow-up):** originally packaged `onyx` imported legacy top-level modules not included in distributions. Fixed in Section 6 by declaring `py-modules` in `pyproject.toml`; rebuilt wheel passes CLI, eval dry-run, and MCP Inspector checks. Source code was not modified.
- **Sdist completeness:** `docs/`, `attachments/`, `requirements.txt`, and legacy root modules are absent from the sdist; tests are included in sdist (not in wheel).
- **License metadata deprecation:** `project.license = { text = "MIT" }` triggers a setuptools deprecation warning; future setuptools builds should use an SPDX string/`license-files`.
- **No PyPI publication:** distribution was only built locally; no upload, trusted publishing, or index install verification performed.
- **No live demo:** the 60-second quickstart walkthrough and 90-second demo were not executed. In particular, the quickstart's `onyx` console flow cannot run from the wheel until the packaging defect is fixed.
- **No live external MCP client acceptance:** Inspector discovery succeeded only against source via `PYTHONPATH`; no Kilo Code/Claude/Antigravity host acceptance session was run.
- **Eval dry-run security checks not clean from wheel (RESOLVED in follow-up):** originally `security_checks` reported false and `unauthorized_decrypts: 1`; after the packaging fix all checks are true with `unauthorized_decrypts=0` and `secret_leaks=0`.
- **Live cross-tokenizer probes and live 490-call eval remain unrun** (pre-existing gaps documented in `README.md`), as do real client sessions and reproducible benchmark publication.

## 5. Changed Files / Cleanup

- Added: `v1_packaging_report.md` (this report).
- Build outputs retained: `dist/dual_key_protocol-1.0.0-py3-none-any.whl`, `dist/dual_key_protocol-1.0.0.tar.gz` (gitignored directory).
- Removed: non-gitignored `dual_key_protocol.egg-info/`, temp venv, temp cwd, and Inspector capture files under `%TEMP%\kilo\onyx-pkg-verify`.
- No source, test, documentation, or configuration files were modified. No `.env` contents or API keys were read or printed.

## 6. Follow-Up Fix (2026-12-28 UTC)

### Fix applied

`pyproject.toml` now declares the legacy compatibility modules so installed distributions are self-contained:

```toml
[tool.setuptools]
py-modules = ["gatekeeper", "sealing", "lexicon_audit"]
```

`[tool.setuptools.packages.find]` with `include = ["onyx*"]` is unchanged. No source or test files were modified. Only `pyproject.toml`, `dist/` (gitignored), temp dirs outside the workspace, and this report were touched.

### Rebuild results

- Cleaned old `dist/` and ran `py -m build` in the project root: **exit 0** (`setuptools==84.2.1` in isolated build env; same non-fatal `project.license` table deprecation warning remains).
- New artifacts (SHA-256):

| File | Size | SHA-256 |
|---|---:|---|
| `dual_key_protocol-1.0.0-py3-none-any.whl` | 131,622 bytes | `C040FBDFFC4BA5FCB18BBF969FD076089EB24A7D4DF9573C68BEC089AC8F46DD` |
| `dual_key_protocol-1.0.0.tar.gz` | 249,343 bytes | `F7B6E4638676CA90966700E63DFDD79716DAD229A2A92D3BBCAE18F5AD0F371A` |

### New wheel contents / metadata

- 30 total entries.
- Top-level modules now present: `gatekeeper.py`, `sealing.py`, `lexicon_audit.py`.
- All 21 `onyx/**/*.py` modules still present.
- `dual_key_protocol-1.0.0.dist-info/`: `METADATA` (`Metadata-Version: 2.4`, `Name: dual-key-protocol`, `Version: 1.0.0`, `License: MIT`, `Requires-Python: >=3.11`, same `Requires-Dist` list), `WHEEL`, `entry_points.txt` (`[console_scripts] onyx = onyx.cli:main`), `top_level.txt` (`gatekeeper`, `lexicon_audit`, `onyx`, `sealing`), `RECORD`, `licenses/LICENSE`.
- No `tests/`, `.env`, secrets, or `__pycache__`/`.pyc` entries in the wheel.
- Sdist now includes `gatekeeper.py`, `sealing.py`, `lexicon_audit.py` at the sdist root.

### Isolated installed-wheel verification (fresh temp venv, temp cwd outside workspace)

Setup:

- `py -m venv --system-site-packages %TEMP%\kilo\onyx-pkg-verify2\venv`
- Installed `dist\dual_key_protocol-1.0.0-py3-none-any.whl` with `--no-deps`: **exit 0**.
- `import onyx, sealing, gatekeeper, lexicon_audit` resolved from venv `site-packages\onyx\__init__.py`; `onyx.__version__ == 1.0.0`.
- All commands were run from a separate temp cwd (`...\onyx-pkg-verify2\cwd`).

| Command (installed wheel, temp cwd) | Exit | Result |
|---|---:|---|
| `<venv>\Scripts\onyx.exe --version` | 0 | `onyx 1.0.0` |
| `<venv>\Scripts\onyx.exe --help` | 0 | Command list shown (`init`, `reseal`, `rotate`, `migrate-legacy`, `recovery`, `recovery-split`, `recovery-restore`, `unlock`, `lock`, `status`, `lens`, `revoke`, `mcp-install`, `doctor`); no `ModuleNotFoundError` |
| `<venv>\Scripts\onyx.exe doctor --help` | 0 | usage printed |
| `<venv>\Scripts\onyx.exe status --help` | 0 | usage printed |
| `<venv>\Scripts\python.exe -m onyx --version` | 0 | `onyx 1.0.0` |
| `<venv>\Scripts\python.exe -m onyx.codex.lexicon_audit --help` | 0 | usage printed |

### Installed-wheel `eval_v1 --dry-run`

Command: `<venv>\Scripts\python.exe -m onyx.bench.eval_v1 --dry-run`

- **Exit 0**, no `ModuleNotFoundError`.
- Schema `onyx.eval_v1.report/1`; `total_calls: 490`; `estimated_off_peak_cost_usd: 0.42777`; `estimated_peak_cost_usd: 0.85554`; `api_calls: 0`; `casd_api_calls: 0`; `off_peak: false`, `peak: true`.
- `security_checks` now clean:
  - `compartment_isolation_verified: true`
  - `unauthorized_decrypts: 0`
  - `secret_leaks: 0`
  - all individual checks `true` (`seal_turn`, `authorized_open`, `compartment_isolation`, `aad_turn_tamper_rejected`, `aad_sym_tamper_rejected`, `no_secret_in_envelopes`, `turn_store_roundtrip`, `untrusted_wrap`).

### MCP Inspector `tools/list` against installed-wheel server (temp cwd)

Command (from temp cwd):

```powershell
npx -y @modelcontextprotocol/inspector --cli --method tools/list --connect-timeout 15000 --format json -- <venv>\Scripts\python.exe -m onyx.mcp_server.server
```

- **PASS**.
- stdout: single JSON `{"result":{"tools":[...]}}`, exactly 5 tools, all `codex_*`:
  1. `codex_status`
  2. `codex_seal_turn`
  3. `codex_render_view`
  4. `codex_mint_subseal`
  5. `codex_revoke_seal`
- stderr: empty. No secrets or passphrase/raw-key parameters in schemas; no stdout corruption.

### Cleanup

- Deleted temp venv, temp cwd, and Inspector capture files under `%TEMP%\kilo\onyx-pkg-verify2`.
- Removed non-gitignored `dual_key_protocol.egg-info/`.
- Retained gitignored `dist/` with the rebuilt artifacts.

### Remaining gaps (post-fix, honest)

- **No PyPI publication:** distribution is built and locally verified only; no upload, trusted publishing, or `pip install dual-key-protocol` from an index.
- **No live demo/quickstart session:** the 60-second quickstart and 90-second demo walkthrough were not executed end-to-end against the installed wheel.
- **No live paid model calls:** 490-call eval was not run live; only `--dry-run` was verified.
- **No live external MCP host acceptance:** Inspector `tools/list` passes against the installed wheel, but no Kilo Code/Claude/Antigravity host acceptance session was run.
- **License metadata deprecation:** `project.license = { text = "MIT" }` still emits the setuptools deprecation warning (future compatibility; left unchanged to avoid unrelated metadata changes).
- **Legacy modules are still root-level files:** the fix packages them as compatibility modules rather than refactoring them into `onyx/`; future cleanup should relocate/retire them.
