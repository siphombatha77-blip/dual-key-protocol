# Onyx v1.0 Release Checklist

Use this checklist for every release upload/publish. Never store API tokens, passphrases, recovery mnemonics, or `.env` contents in this file, shell history, or the repository.

## 1. Pre-flight (offline)

- [ ] `py -m pytest -q` passes (expected: 1024 passed, 2 skipped on Windows).
- [ ] `py -m onyx --version` prints `onyx 1.0.0`.
- [ ] `py -m onyx.bench.eval_v1 --dry-run` exits 0: 7 suites/490 calls, real security checks true, 0 unauthorized decrypts, 0 leaks.
- [ ] `py -m onyx.codex.lexicon_audit --help` exits 0.
- [ ] `bench_v1_results.json` exists with `acceptance.all_passed == true` (or the documented known-issue note if a future live run regresses).
- [ ] `mcp_acceptance_report.md` reflects the latest live MCP acceptance run.
- [ ] No `aegis_master.sealed.json*` vault/ledger/lens/turn/unlock artifacts in repo root; `.env` is present locally but ignored by git.
- [ ] `docs/DEMO_SCRIPT.md` and `CHANGELOG.md` are up to date.

## 2. Build and audit artifacts

Clean old outputs, then build with `py -m build`. Confirm no `project.license` deprecation warning.

```powershell
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue dist, build, dual_key_protocol.egg-info
py -m build
py -m twine check dist/*
```

- [ ] Wheel exists: `dist/dual_key_protocol-1.0.0-py3-none-any.whl`
- [ ] Sdist exists: `dist/dual_key_protocol-1.0.0.tar.gz`
- [ ] Record sizes and SHA-256 hashes for both artifacts in `v1_release_build_report.md` and README/CHANGELOG release artifact sections.
- [ ] Recursive wheel/sdist audit: zero `.env*`, `tests/`, result/telemetry JSON, vault/ledger/lens/turn/unlock files, `__pycache__`, `.pytest_cache`, or real secret-like credentials.
- [ ] Sdist includes `README.md`, `LICENSE`, `CHANGELOG.md`, `pyproject.toml`, `requirements.txt`, `MANIFEST.in`, `onyx/**`, legacy compatibility modules, `docs/*.md` (including this checklist and `DEMO_SCRIPT.md`), and `attachments/{obsidian_codex.md,obsidian_codex_v1.md,aegis_seal.sealed.json}`.
- [ ] `MANIFEST.in` still prunes `tests/`.

## 3. Clean-venv wheel smoke

Use a temp venv outside the repository (`--system-site-packages` is acceptable for local verification, or install dependencies fresh for a true external check):

```powershell
$venv = Join-Path $env:TEMP ("onyx-verify-" + [guid]::NewGuid().ToString("N"))
py -m venv --system-site-packages $venv
& "$venv\Scripts\python.exe" -m pip install --no-deps dist\dual_key_protocol-1.0.0-py3-none-any.whl
Push-Location $env:TEMP
& "$venv\Scripts\onyx.exe" --version
& "$venv\Scripts\onyx.exe" --help
& "$venv\Scripts\python.exe" -m onyx.bench.eval_v1 --dry-run
Pop-Location
Remove-Item -Recurse -Force $venv
```

- [ ] `onyx --version` -> `onyx 1.0.0`
- [ ] `onyx --help` exit 0
- [ ] eval dry-run exit 0 (490 calls, security checks true)
- [ ] Temp venv removed.

## 4. Publish gates (require user credentials; do not run without explicit instruction)

TestPyPI first, using a token supplied only through the current process environment:

```powershell
$env:TWINE_USERNAME = "__token__"
$env:TWINE_PASSWORD = "<YOUR_TESTPYPI_TOKEN>"
py -m twine upload --repository testpypi dist/*
Remove-Item Env:TWINE_USERNAME, Env:TWINE_PASSWORD

# Verify in a clean temp venv
py -m pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ dual-key-protocol==1.0.0
onyx --version
```

Then PyPI:

```powershell
$env:TWINE_USERNAME = "__token__"
$env:TWINE_PASSWORD = "<YOUR_PYPI_TOKEN>"
py -m twine upload dist/*
Remove-Item Env:TWINE_USERNAME, Env:TWINE_PASSWORD
```

- [ ] TestPyPI upload succeeded (if used) and clean-venv index install verified.
- [ ] PyPI upload succeeded.
- [ ] Clean-venv `py -m pip install dual-key-protocol==1.0.0` verified (`onyx --version`, `onyx --help`, `eval_v1 --dry-run`).
- [ ] Tokens removed from environment; no token written to any file.

## 5. Manual launch verification (no paid provider keys required)

- [ ] **Demo recording:** record the 90-second script in `docs/DEMO_SCRIPT.md` (terminal + Kilo Code). Use fake PII only; never show real passphrases, recovery mnemonics, `.env`, API keys, or unlock handles.
- [ ] **Kilo Code:** confirm `~/.config/kilo/kilo.jsonc` (or project `.kilo/kilo.jsonc`) contains top-level `mcp` with `type: local`, absolute command, `timeout: 30000`; open Kilo Code and confirm the 5 `codex_*` tools are discoverable.
- [ ] **Google Antigravity:** confirm `~/.gemini/config/mcp_config.json` contains top-level `mcpServers` with absolute command/args/env; run `agy mcp add onyx -- <abs-python> -m onyx.mcp_server.server` if needed.
- [ ] **Claude Desktop (if available):** add the absolute stdio server command to Claude Desktop config; confirm tool discovery. No Anthropic API key or paid credits are required for local Onyx/Cli usage.
- [ ] Run a manual `codex_status` → `codex_seal_turn` → `codex_mint_subseal` → `codex_render_view` → `codex_revoke_seal` smoke per client; verify raw PII is denied and post-revoke render returns `SEAL_REVOKED`.
- [ ] **Anthropic tokenizer probe:** intentionally deferred for v1.0; do not purchase an Anthropic API key for release. Document as deferred.

## 6. Final gate before announcing

- [ ] `py -m pytest -q`
- [ ] `py -m onyx --version`
- [ ] `py -m onyx.bench.eval_v1 --dry-run`
- [ ] `py -m twine check dist/*`
- [ ] Clean root: no throwaway vault/runtime artifacts; `.env` ignored; `git status` (if git repo) contains only intended release files.
- [ ] Update `v1_release_build_report.md` with final hashes and exact commands/results.
- [ ] Publish release notes (CHANGELOG v1.0.0) and demo link.
