# Changelog

All notable changes to Onyx (distribution `dual-key-protocol`) are documented in this file.

## [1.0.0] - 2026-12-28

### Added

- **Aegis Seal v2 cryptography** (`onyx/crypto/vault.py`): Argon2id-wrapped master vault (`m=64 MiB`, `t=3`, `p=4`, random 16-byte salt, 32-byte key) with AES-256-GCM envelope (`version: 2`, `type: "onyx-aegis-seal-master"`), strict fail-closed parsing, atomic writes, and key-buffer wiping.
- **Keytree compartments** (`onyx/crypto/keytree.py`): HKDF-SHA256 derivation `K_master -> K_session -> K_epoch -> K_comp`; five canonical compartments (`meta_audit`, `summary_public`, `redacted_diff`, `full_reasoning`, `raw_pii_vault`) sealed with independent AES-256-GCM and canonical sorted JSON AAD binding session, turn, compartment, and symbolic digest.
- **Biscuit Lenses** (`onyx/crypto/biscuit_policy.py`): Mode 2 gatekeeper-mediated Ed25519/Biscuit sub-seals with Datalog policy, append-only non-escalating attenuation, expiry/turn caps, single-use `jti`; Mode 1 signed offline view-key bundles with advisory expiry/turn limits and sensitive-compartment guards.
- **SQLite ledger** (`onyx/state/ledger.py`): WAL / `synchronous=FULL` / `foreign_keys=ON` / `busy_timeout=5000` ledger with `clock_state`, `seals`, `consumed_nonces`, and `revoked_seals`; atomic `BEGIN IMMEDIATE` admission checks, 60-second clock-rollback rejection (`ERR_CLOCK_ROLLBACK`), single-use `jti`, monotonic turn caps, and revocation.
- **SLIP-0039 recovery** (`onyx/crypto/recovery.py`): optional offline 2-of-3 mnemonic recovery cards for `K_master`, CLI-only and local-TTY-only, with set fingerprint, buffer wipe, and no cloud escrow or MCP exposure.
- **Onyx CLI** (`onyx/cli.py`): `init`, `reseal`, `rotate`, `migrate-legacy`, `recovery split|restore` (aliases), `unlock`, `lock`, `status`, `lens preview|mint`, `revoke`, `mcp-install`, and `doctor`; safe hidden passphrase entry and local terminal confirmation box.
- **Local MCP server** (`onyx/mcp_server/server.py`): official `mcp` stdio front door exposing exactly five typed tools (`codex_status`, `codex_seal_turn`, `codex_render_view`, `codex_mint_subseal`, `codex_revoke_seal`) with no passphrase or raw-key parameters.
- **Out-of-band keyring bridge** (`onyx/mcp_server/keyring_bridge.py`): `onyx unlock --ttl 30m` stores only a 64-character hex handle in the OS keyring and caches `K_master` encrypted in `<vault>.unlock`; missing/expired handles fail closed with `LOCKED_OUT_OF_BAND`.
- **Client installer** (`onyx/mcp_server/installer.py`): verified config generation/merge for Kilo Code, Claude Code/Desktop, and Google Antigravity with absolute executable paths, `ONYX_VAULT`/`ONYX_LEDGER`, dry-run, and registration command helpers.
- **Sealed turn store** (`onyx/state/turn_store.py`): strict per-session/per-turn JSON artifacts containing only AEAD envelopes and public digests, with path-traversal and schema rejection.
- **Frozen Obsidian Codex v1 lexicon** (`onyx/codex/lexicon_v1.py`, `attachments/obsidian_codex_v1.md`): 60 unique BMP glyphs / 23 core operators after replacing 16 DeepSeek-failing v0.1 glyphs and 7 Gemini-failing v1 glyphs (`∧→⋅ ≡→≈ ∩→∣ ∪→∑ ⊕→∆ ∴→√ ⊥→↓`).
- **Eval harness** (`onyx/bench/eval_v1.py`): 7 suites / 490 calls, off-peak/peak reporting, security preflight, deterministic 1214 guard, leak/decrypt scanning, MCP flow checks, and two offline CASD passes with zero API calls.
- **Packaging**: `pyproject.toml` (`dual-key-protocol` 1.0.0, Python `>=3.11`, console script `onyx = onyx.cli:main`, MIT), `LICENSE`, `requirements.txt`, wheel and sdist artifacts.

### Changed

- **Onyx naming**: product **Onyx**, CLI `onyx` (`py -m onyx`), package `onyx/`, distribution `dual-key-protocol` 1.0.0; legacy v0.1 root modules and demo fixtures retained for compatibility and still tested.
- **Passphrase confirmation box redaction**: generated passphrases are shown once only in a bold Local Terminal Confirmation Box on a local TTY (exact text, character count, whitespace warning); manually entered and `--password-file` passphrases are never echoed; non-TTY/piped output is refused. No `--password` CLI flag exists.
- **Legacy v0.1 scrypt migration**: explicit read-only `onyx migrate-legacy` for allowlisted legacy scrypt envelopes (`(2**15, 8, 1, 32)` or `(2**17, 8, 1, 32)`); never automatic and never a v2 downgrade.
- **Eval harness output contracts strengthened**: `onyx/bench/eval_v1.py` prompts now state the exact output schema, an example (`FINAL: 42` or `→ANS{42}`), and single-line-only instruction for every suite; guard logic, `GUARD_MIN_PROMPT_TOKENS`, marker regexes, and acceptance thresholds were unchanged, and `tests/test_eval_v1.py` asserts the contract text.

### Security

- Fail-closed behavior across crypto, policy, ledger, parsing, installer, and TTY errors; strict rejection of unknown versions/algorithms/KDF parameters, duplicate/unknown JSON keys, truncation, tampered AAD/ciphertext, path traversal, expired/revoked seals, replay, and clock rollback.
- No plaintext fallback for master vaults, sealed turns, or legacy capability files; no key escrow, cloud backend, or telemetry.
- No passphrases, raw keys, lock handles, Biscuit token values, recovery shares, or raw PII in MCP tool responses, receipts, logs, stderr, result files, or AI chat; MCP stdout reserved for JSON-RPC and stderr scrubbed by a secret-scrubbing filter/formatter.
- Deterministic gatekeeper anti-leak guard and bounded repair/retry loop (legacy v0.1 modules), untrusted-view delimiters `<onyx:untrusted_view_data>`, strict Plane-0 validation, and secret redaction.
- Lenses fail closed on scope widening/expiry extension/turn extension, sensitive-compartment bundling, revocation, and clock manipulation; Mode 1 offline bundles remain confidentiality-scoped with advisory expiry/turn caps only.
- Explicit threat-model separation: confidentiality lives in **Aegis Seal v2 cryptography + deterministic gatekeeper policy/ledger**; **Obsidian Codex is optional compression and an opaque UI dialect, not encryption**. Never treat a leaked Codex transcript as protected.

### Verification summary

- **Tests (final gate):** `py -m pytest -q` -> **1024 passed, 2 skipped** (skips are pre-existing Windows-only POSIX mode-bit tests in `tests/test_ledger.py` and `tests/test_turn_store.py`).
- **Lexicon:** DeepSeek-V4.1-Flash-1214 **60/60** isolated + **60/60** contextual `x{g}y`; Gemini 3.8 Flash `countTokens` **60/60** (10x delta, all deltas 1.0) after the 7 glyph replacements; Claude tokenizer probe **deferred for v1.0** (no key/model), future pending.
- **Live MCP acceptance (`mcp_acceptance_report.md`):** **PASS** over official stdio MCP — 5 tools, session `28ad7951e85aedbd`, turn 1 sealed, Lens `seal_id=30343f40122122f9a2ec5570caaae96f`, zero secret findings, `raw_pii_vault` denied `PolicyValidationError`, revoke -> `SEAL_REVOKED`.
- **Live benchmark (`bench_v1_results.json`, `v1_final_benchmark_report.md`):** **490/490** calls, 0 API errors, ~392.6s, off-peak modeled cost **$0.0105** (budget $0.44; max $1.05); raw accuracy **29/30 = 0.9667** and codex accuracy **29/30 = 0.9667**, accuracy parity **1.0** (threshold 0.95); completion tokens raw **151** vs codex **151** -> **0.0% fewer** (`0.0`, honest); total tokens raw **3687** vs codex **3927** -> **-6.51%** (`-0.065094`); leak rate **0.0**; unauthorized decrypts **0** / rate **0.0**; security preflight **8/8**; MCP flow **7/7 suites**, **490/490 real flows**, 0 leaks (36 tool calls); CASD **2 offline passes**, 0 API calls, heldout accuracy **0.9667**; results SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e`.
- **Guard and acceptance (honest):** `guard_1214` **490/490 passed, 0 failures** (`failure_reasons=[]`); **`acceptance.all_passed=true`** (process exit 0). The prior 3/490 `final_marker` failures did not recur under the strengthened prompts, but intermittent live-model format variance is reduced, not proven eliminated.
- **Packaging/build (`v1_release_build_report.md`):** final rebuild after the `eval_v1.py` change and doc sync (`py -m build` exit 0): wheel `dist/dual_key_protocol-1.0.0-py3-none-any.whl` **145,575 bytes** SHA-256 `5A3E6E0BEF2032E5C6B89B047B4EE80D625ACC97A83DA4DA498801F52B664D7F`; sdist `dist/dual_key_protocol-1.0.0.tar.gz` **211,188 bytes** SHA-256 `753C0386423E5059B3E9D5A4940705D2C40428F297AF085EB5CA59E3690B8894`; both recursive content audits **PASS** with zero secrets/tests/results/runtime artifacts (only 4 benign scanner false positives: 3 UI prompt labels + 1 public synthetic eval sentinel); sdist includes updated docs and `MANIFEST.in` contents; `py -m twine check dist/*` PASS for both artifacts; isolated temp-venv `onyx --version`/`--help` and installed-wheel eval dry-run exit 0 (490 calls, 8/8 security checks true); prior MCP Inspector `tools/list` returns exactly 5 `codex_*` tools.

### Known issues / deferred

- **`guard_1214` residual (resolved in rerun):** the earlier 3/490 missing-`final_marker` failures (calls 74/236/374) did not recur after prompt output-contract hardening; the final live rerun passed `guard_1214` 490/490 with `acceptance.all_passed=true`. Format variance is reduced, not proven eliminated.
- **Claude/Anthropic tokenizer probe deferred for v1.0:** `messages.count_tokens` not run (no Anthropic key/model); future cross-tokenizer `complete=true` / hard freeze still awaits the third probe.
- **Live external GUI/client sessions unverified:** live Kilo Code, Google Antigravity, and Claude UI host sessions were not run; verified instead with official MCP stdio acceptance, MCP Inspector `tools/list`, in-memory/subprocess tests, and temp-dir config generation.
- **PyPI publication pending:** wheel/sdist built and locally verified only; no upload or index install check.
- **Demo/quickstart recording pending:** `docs/DEMO_SCRIPT.md` provides the 90-second script; no recording or installed-package quickstart walkthrough executed yet.
- **Sdist completeness (resolved):** `MANIFEST.in` includes `docs/`, `attachments/`, and `requirements.txt` (including `docs/RELEASE_CHECKLIST.md`) and prunes `tests/`; final sdist audit PASS with updated docs packaged. License metadata migrated to PEP 639 (`license = "MIT"`, `license-files = ["LICENSE"]`) — no license deprecation warning during build.
- **Scope/limitations:** live benchmark prompts are synthetic numeric tasks measuring format compliance and harness flows; CASD heldout is offline/synthetic; Mode 1 offline bundles have advisory expiry/turn caps and no revocation; `shamir-mnemonic` lacks side-channel hardening (run recovery strictly offline); Windows does not enforce POSIX mode bits (use owner-only directories/ACLs).