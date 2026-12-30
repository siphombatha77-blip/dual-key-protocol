# Onyx v1.0

[![PyPI](https://img.shields.io/pypi/v/dual-key-protocol.svg)](https://pypi.org/project/dual-key-protocol/)
[![CI](https://github.com/siphombatha77-blip/dual-key-protocol/actions/workflows/ci.yml/badge.svg)](https://github.com/siphombatha77-blip/dual-key-protocol/actions/workflows/ci.yml)

**PGP & Programmable View Keys for AI Sessions — local-first, model-agnostic, MCP-native.**

Onyx is the v1.0 flagship release of the Dual-Key Protocol (`dual-key-protocol` 1.0.0, CLI `onyx`, Python package `onyx/`, MIT licensed). It seals AI work sessions into isolated encrypted compartments and lets you mint attenuated, expiring view keys ("Lenses") for clients, collaborators, or auditors without exposing raw reasoning or PII. Everything runs locally; there is no cloud backend, key escrow, or telemetry.

## Demo Videos

- **3-minute full product tour:** [demo/onyx_v1_demo_180s.mp4](demo/onyx_v1_demo_180s.mp4) — 182.06s (~3:02), 1280x720, 30fps, H.264 (`yuv420p`)/AAC with real TTS narration (`en-ZA-LukeNeural`), 13 scenes covering passphrase UX, SLIP-0039 recovery, ledger hardening, Mode-1 vs Mode-2 Lenses + attenuation, Obsidian Codex tokenizer audit, verified metrics, threat model, and CTA. Storyboard: [onyx_v1_demo_180s.json](demo/onyx_v1_demo_180s.json) · Subtitles: [onyx_v1_demo_180s.srt](demo/onyx_v1_demo_180s.srt) · Poster: [onyx_v1_demo_180s.png](demo/onyx_v1_demo_180s.png) · Report: [IRIS_VIDEO_PRO_REPORT.md](demo/IRIS_VIDEO_PRO_REPORT.md).
- **90-second launch trailer:** [demo/onyx_v1_demo_720p.mp4](demo/onyx_v1_demo_720p.mp4) — 89.0s, 1280x720, 30fps, H.264 (`yuv420p`)/AAC with real TTS narration (`en-ZA-LukeNeural`), 8 scenes. Storyboard: [onyx_v1_demo_90s.json](demo/onyx_v1_demo_90s.json) · Subtitles: [onyx_v1_demo_720p.srt](demo/onyx_v1_demo_720p.srt) · Poster: [onyx_v1_demo_720p.png](demo/onyx_v1_demo_720p.png).

These are **real MP4 videos** rendered by the **I.R.I.S. Video Studio Pro** pipeline with real audio narration at 1280x720, 30 fps, standard `yuv420p`. The renders use smooth static typography (opacity-only 0.30s fade, no translate/scale motion), keeping held text pixel-stable. See [IRIS_VIDEO_PRO_REPORT.md](demo/IRIS_VIDEO_PRO_REPORT.md) for render details, hashes, and the source-to-stable file map, and [demo/README.md](demo/README.md) for playback notes.
## What Onyx Is (and Where Confidentiality Lives)

Onyx separates three concerns that are easy to conflate:

1. **Confidentiality — Aegis Seal v2 cryptography.** Real confidentiality lives 100% in Aegis Seal v2. A 32-byte `K_master` is stored in the default vault `aegis_master.sealed.json` under an **Argon2id** key (`m=64 MiB` / 65536 KiB, `t=3`, `p=4`, 16-byte random salt, 32-byte derived key) and wrapped with AES-256-GCM (12-byte nonce, 16-byte tag) in a strict, versioned envelope (`version: 2`, `type: "onyx-aegis-seal-master"`, `seal: "argon2id-aes256gcm-v2"`). No plaintext fallback exists.
   - **Key tree:** `K_master -> K_session = HKDF-SHA256(K_master, info="session:"+sid) -> K_epoch = HKDF-SHA256(K_session, info="epoch:"+str(turn//10)) -> K_comp = HKDF-SHA256(K_epoch, info="comp:"+compartment)`.
   - **Five canonical compartments:** `meta_audit`, `summary_public`, `redacted_diff`, `full_reasoning`, `raw_pii_vault`. Each compartment is sealed independently with AES-256-GCM (12-byte random nonce, 16-byte tag) and canonical sorted JSON AAD `{"comp","sid","sym_sha256","turn","v":2}` (UTF-8, `sort_keys=True`, compact separators). `sym_sha256` is the SHA-256 of the turn's symbolic payload, so swapping turn, session, compartment, or digest fails authentication.
   - **Fail-closed parsing:** unknown versions, algorithms, KDF parameters, duplicate JSON keys, truncation, or tampered AAD/ciphertext are rejected with generic, secret-free errors.
2. **Obsidian Codex — optional compression and default-opaque UI dialect, NOT encryption.** Obsidian Codex is a Plane-0 symbolic DSL that can compress context and keep casual screen views compact. It is **not** a confidentiality boundary: any capable model can approximate or back-translate symbolic content. Never treat a leaked Codex transcript as protected. The frozen v1 candidate files are `onyx/codex/lexicon_v1.py` + `attachments/obsidian_codex_v1.md` (60 glyphs, 23 core operators): DeepSeek-V4.1-Flash-1214 passes 60/60 (isolated + contextual) and Gemini 3.8 Flash passes 60/60 (10× delta) after replacing 7 Gemini-failing glyphs (`∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`; see `lexicon_v1_report.md`). Claude/Anthropic tokenizer probe (`messages.count_tokens`) is deferred for v1.0 (no key/model in this environment) and remains a future probe; the v0.1 codex remains at `attachments/obsidian_codex.md`.
3. **Lenses — attenuated view keys in two modes.**
   - **Mode 1 — Offline View-Key Bundle (`offline_bundle`):** a signed (optionally passphrase-wrapped) bundle containing only derived per-turn `K_comp` keys for pre-redacted compartments (`meta_audit`, `summary_public`, `redacted_diff`). It works fully offline; **expiry and turn caps are advisory only**, revocation is unavailable, and sensitive compartments (`full_reasoning`, `raw_pii_vault`) are forbidden by the CLI/MCP. Recipients can copy decrypted plaintext.
   - **Mode 2 — Gatekeeper-Mediated Biscuit Sub-Seal (`biscuit`):** an Ed25519-signed `biscuit-python` token carrying `session_id`, `allowed_compartments`, `exp_utc`, `max_turns`, and `jti`. The token contains **no raw compartment keys**. A live local gatekeeper enforces Datalog policy, expiry, turn caps, `jti` replay, and revocation against the SQLite ledger before decrypting. Append-only attenuation blocks reject scope widening and expiry/turn extension.
4. **Persistent ledger — SQLite WAL.** The local ledger (default `<vault>.ledger.sqlite3`) runs every connection with `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON`, `busy_timeout=5000`. Every admission check, nonce consumption, turn increment, revocation, and clock update runs in one `BEGIN IMMEDIATE` transaction. Tables are exactly `clock_state`, `seals`, `consumed_nonces`, and `revoked_seals`. Wall-clock rollback beyond 60 seconds fails closed with `ERR_CLOCK_ROLLBACK`; `jti` values are single-use; turn indices are strictly increasing and capped by `max_turns`.
5. **Recovery — zero-backdoor offline SLIP-0039.** Optional 2-of-3 human-readable mnemonic cards split `K_master` via `shamir-mnemonic` (SLIP-0039). Any two cards restore `K_master` into a fresh vault with a new passphrase. There is no cloud escrow or recovery backdoor. Recovery is CLI-only, never exposed via MCP, requires a local interactive TTY, and wipes mutable key buffers. Caveat: `shamir-mnemonic` is a reference implementation without side-channel hardening; run recovery strictly offline.

## Quickstart

Requires Python `>=3.11`. On Windows use `py` (bare `python` may be a stub). Install dependencies with `py -m pip install -r requirements.txt` (or install the package with `py -m pip install -e .`; the console script is `onyx = onyx.cli:main`).

**Passphrase channels.** Supply passphrases only via a local `getpass` prompt (hidden entry + confirmation) or `--password-file <path>` (single UTF-8 line; trailing newline stripped, spaces preserved). Interactive `init`/`reseal`/`rotate`/`recovery restore` also offer `--generate-passphrase` (CSPRNG memorable passphrase from a local syllable wordlist). There is **no `--password` flag** anywhere. Passphrases are never logged, never accepted over MCP or in chat, and never written to results. On a local TTY, auto-generated passphrases are shown once in a bold **Local Terminal Confirmation Box** with the exact text, character count, and a preserve-exactly warning when leading/trailing whitespace exists; manual/interactive and `--password-file` passphrases are never echoed (only count/source/whitespace warnings). Non-TTY/piped stdout is refused for generated passphrases. Recovery cards are printed only to a local TTY.

```powershell
# 1. Create a v2 vault and master ledger seal
# Defaults: vault aegis_master.sealed.json; ledger aegis_master.sealed.json.ledger.sqlite3
py -m onyx init
py -m onyx init myvault.sealed.json --password-file C:\secure\pw.txt --max-turns 200 --valid-days 365
py -m onyx init --generate-passphrase --recovery

# 2. Out-of-band unlock for MCP clients (stores only a 64-char hex handle in the OS keyring;
#    the master key is cached encrypted in <vault>.unlock with a TTL)
py -m onyx unlock --ttl 30m
py -m onyx status
py -m onyx status --json
py -m onyx lock

# 3. Preview lens blast radius, then mint and revoke
py -m onyx lens preview --compartments summary_public,redacted_diff --ttl-minutes 60 --max-turns 3 --mode biscuit
py -m onyx lens mint --compartments summary_public,redacted_diff --ttl-minutes 60 --max-turns 3 --mode biscuit
py -m onyx lens mint --compartments summary_public,redacted_diff --ttl-minutes 60 --max-turns 3 --mode offline_bundle
py -m onyx revoke <seal_id> --reason "engagement ended"

# 4. MCP client install (kilo | claude | antigravity); --dry-run previews, --target writes elsewhere
py -m onyx mcp-install --client kilo --dry-run
py -m onyx mcp-install --client claude
py -m onyx mcp-install --client antigravity

# 5. Recovery (local interactive TTY only; any 2 of 3 SLIP-0039 cards restore K_master)
py -m onyx recovery split --vault aegis_master.sealed.json
py -m onyx recovery restore restored.sealed.json --source-vault aegis_master.sealed.json
# Aliases: recovery-split / recovery-restore

# 6. Health check and key maintenance
py -m onyx doctor
py -m onyx reseal aegis_master.sealed.json --old-password-file old.txt --new-password-file new.txt
py -m onyx rotate aegis_master.sealed.json --old-password-file old.txt --new-password-file new.txt --recovery

# 7. Explicit legacy v0.1 scrypt-envelope migration (read-only source; never automatic)
py -m onyx migrate-legacy attachments/aegis_seal.sealed.json migrated_v2.sealed.json --old-password-file legacy.txt
```

`onyx doctor` checks the v2 envelope/KDF parameters, ledger WAL/pragmas/integrity/foreign keys/schema/clock high-water, seal registration, absence of legacy plaintext files (`attachments/attachment_a.md`, `attachments/attachment_b.json`), and stray `*.tmp` files next to the vault. `reseal` rewraps the same `K_master` under a fresh Argon2id salt/nonce/passphrase; `rotate` rewraps the passphrase (and optionally reprints recovery cards; existing cards still correspond to the same `K_master`). `migrate-legacy` only accepts allowlisted legacy v1 scrypt envelopes (`(2**15, 8, 1, 32)` or `(2**17, 8, 1, 32)`), rejects plaintext, and never auto-downgrades a v2 vault.

### Local MCP Front Door

The MCP server uses the official `mcp>=2.3.0` `MCPServer` over stdio (`py -m onyx.mcp_server.server`). It exposes exactly five typed tools and no passphrase or raw-key parameters:

- `codex_status() -> dict` — lock state, remaining TTL, session id, compartment names, protocol version.
- `codex_seal_turn(session_id, symbolic_payload, compartments) -> dict` — validates Plane-0 lexicon, seals compartments with HKDF/AES-GCM/canonical AAD, updates ledger/turn counters, returns public digests only.
- `codex_render_view(session_id, turn_index, subseal_ref=None) -> dict` — authorizes via one ledger transaction (revocation, clock, expiry, turn cap, Biscuit Datalog), decrypts only authorized compartments, wraps text in non-instruction delimiters `<onyx:untrusted_view_data>`.
- `codex_mint_subseal(session_id, compartments, ttl_minutes, max_turns, mode="biscuit"|"offline_bundle") -> dict` — writes an owner-only sub-seal file (default `<vault>.lenses/`) and returns path + non-secret receipt metadata.
- `codex_revoke_seal(seal_id, reason="") -> dict` — atomic ledger revocation (works while locked).

Unlock state comes only from `onyx unlock` via the OS keyring: the keyring stores only a 64-character hex handle (128 bytes UTF-16LE, well under Windows Credential Manager's 2,560-byte cap); the master key is cached encrypted in `<vault>.unlock` using HKDF-SHA256 from the handle and AES-256-GCM. Missing/expired handles produce structured `LOCKED_OUT_OF_BAND` responses instructing the user to run `onyx unlock --ttl 30m` locally. Logging goes only to stderr through a secret-scrubbing filter/formatter; stdout is reserved for JSON-RPC framing. Environment overrides: `ONYX_VAULT`, `ONYX_LEDGER`, `ONYX_TURNS` (default `<vault>.turns`), `ONYX_SUBSEALS` (default `<vault>.lenses`).

`mcp-install` writes absolute executable paths and `ONYX_VAULT`/`ONYX_LEDGER` env values into the verified late-2026 client matrix:

| Client | Config path | Top-level key / schema |
|---|---|---|
| Kilo Code | `~/.config/kilo/kilo.jsonc` (global) or `.kilo/kilo.jsonc` (project) | `"mcp"` with local entry `"type": "local"`, `"command": [abs python, "-m", "onyx.mcp_server.server"]`, `"environment"`, `"timeout": 30000` |
| Claude Code / Desktop | `~/.claude.json`, project `.mcp.json`, Windows `%APPDATA%\Claude\claude_desktop_config.json` | `"mcpServers"` with `"command"` string, `"args"` array, `"env"`; registration helper: `claude mcp add --transport stdio onyx -- <abs command>` |
| Google Antigravity | `~/.gemini/config/mcp_config.json` (Windows `%USERPROFILE%\.gemini\config\mcp_config.json`), workspace `.agents/mcp_config.json` | `"mcpServers"` with `"command"`, `"args"`, `"env"`; defaults to global (workspace config needs Workspace Trust) |

### Demo-Only Warning and Legacy v0.1 Mapping

The committed legacy files `attachments/obsidian_codex.md` (Obsidian Codex, formerly Attachment A / `attachments/attachment_a.md`) and `attachments/aegis_seal.sealed.json` (Aegis Seal, formerly Attachment B / `attachments/attachment_b.json`) use **known demo shares**, a fixed demo nonce (`demo-session-2026-12-27`), and a one-year TTL. The legacy sealed demo is protected only by an owner-held passphrase not stored in this repository or README; tests use a test-only passphrase in `tests/conftest.py`. These fixtures exist only for offline tests, dry runs, and reproducible fixture checks; they provide no production security and must not be used for live sessions. The old plaintext attachment paths were removed and remain gitignored. v0.1 root modules (`gatekeeper.py`, `sealing.py`, `bench.py`, `drift_bench.py`, `tool_relay.py`, `lexicon_audit.py`, `rotation_audit.py`) remain for compatibility and are still tested. Never commit `.env`, passphrases, password files, vaults, ledgers, turn stores, lenses, or shares.

## Repository File Map

| Path | Role |
|---|---|
| `onyx/__init__.py`, `onyx/__main__.py` | Package version (`1.0.0`) and `py -m onyx` entry point |
| `onyx/cli.py` | Operator CLI: `init`, `reseal`, `rotate`, `migrate-legacy`, `recovery` (`split`/`restore` + aliases), `unlock`, `lock`, `status`, `lens` (`preview`/`mint`), `revoke`, `mcp-install`, `doctor`; safe passphrase TTY UX |
| `onyx/crypto/vault.py` | Aegis Seal v2 Argon2id/AES-256-GCM master envelope, strict parser, atomic writes, allowlisted legacy scrypt migration |
| `onyx/crypto/keytree.py` | HKDF-SHA256 `K_master -> K_session -> K_epoch -> K_comp` tree, five-compartment AES-256-GCM seal/open with canonical AAD |
| `onyx/crypto/biscuit_policy.py` | Mode-2 Biscuit mint/attenuate/verify; Mode-1 signed offline view-key bundles; sensitive-compartment guards |
| `onyx/crypto/recovery.py` | CLI-only offline SLIP-0039 2-of-3 split/restore, card formatting, set fingerprint, TTY guard, buffer wipe |
| `onyx/state/ledger.py` | SQLite WAL BEGIN IMMEDIATE ledger: clock high-water, seals, single-use `jti`, turn caps, monotonic turns, revocation, legacy JSON import |
| `onyx/state/turn_store.py` | Per-session sealed turn artifact store (`<dir>/<sid>/turn_<n>.json`), strict schema, no plaintext/keys |
| `onyx/codex/anti_leak.py` | Plane-0 validation, deterministic locked leak guard delegate, untrusted-data delimiters, secret redaction |
| `onyx/codex/lexicon_v1.py` | Frozen v1.0 candidate symbol table (60 glyphs, 23 core operators, 16-glyph old-to-new map, 7-glyph Gemini replacement map, static audit) |
| `onyx/codex/lexicon_audit.py` | Cross-tokenizer audit: local DeepSeek exact probe, free Anthropic/Gemini 10x differential probes, pruning report |
| `onyx/mcp_server/server.py` | Official MCP stdio server with exactly five tools, secret-scrubbed stderr logging, path resolution |
| `onyx/mcp_server/keyring_bridge.py` | Out-of-band unlock: 64-hex keyring handle, encrypted `<vault>.unlock` cache, TTL parsing, lock/status |
| `onyx/mcp_server/installer.py` | Client config paths/generators/merger for Kilo Code, Claude, Antigravity; absolute paths; dry-run; registration commands |
| `onyx/bench/eval_v1.py` | Off-peak 7-suite/490-call eval harness, peak-window guard, cost model, deterministic 1214 guard, offline CASD passes |
| `attachments/obsidian_codex.md` | Legacy v0.1 public Obsidian Codex demo fixture (Share A) |
| `attachments/obsidian_codex_v1.md` | Frozen v1.0 Codex lexicon: 60/60 DeepSeek-V4.1-Flash-1214 isolated+contextual and 60/60 Gemini 3.8 Flash (10× delta) after 7 glyph replacements; Claude tokenizer probe deferred for v1.0 (future pending) |
| `attachments/aegis_seal.sealed.json` | Legacy v0.1 scrypt-sealed demo Aegis Seal (read-only migration source; demo only) |
| `docs/V1_ARCHITECTURE_AND_ROADMAP.md` | Extracted v1.0 strategy/source-of-truth document (PDF text) |
| `docs/ARCHITECTURE.md` | Onyx v1.0 implementation status plus historical v0.1 architecture/invariants |
| `v1_verification_report.md`, `lexicon_v1_report.md`, `mcp_acceptance_report.md`, `v1_final_benchmark_report.md`, `bench_v1_results.json`, `v1_release_build_report.md` | Final verification status (plus preserved history), lexicon resolution, live MCP acceptance, final live benchmark report + result JSON, and final release build/cleanliness report |
| `v1_live_eval_report.md`, `v1_packaging_report.md` | Earlier live eval and packaging/MCP Inspector reports (historical; superseded by the final benchmark/release-build reports) |
| `CHANGELOG.md`, `docs/DEMO_SCRIPT.md` | v1.0.0 release changelog and 90-second launch demo script |
| `bench_report.md`, `drift_report*.md`, `tool_relay_report.md`, `rotation_report.md`, `store_boundary_report.md` | Historical v0.1 benchmark/verification reports |
| `gatekeeper.py`, `sealing.py`, `bench.py`, `drift_bench.py`, `tool_relay.py`, `lexicon_audit.py`, `rotation_audit.py` | Legacy v0.1 modules kept compatible and tested |
| `tests/` | Offline pytest suite: v1 tests (`test_vault_v2.py`, `test_keytree.py`, `test_biscuit_policy.py`, `test_ledger.py`, `test_recovery.py`, `test_mcp_server.py`, `test_keyring_bridge.py`, `test_installer.py`, `test_turn_store.py`, `test_anti_leak.py`, `test_lexicon_v1.py`, `test_cross_tokenizer_audit.py`, `test_eval_v1.py`, `test_cli_safe_prompt.py`, `test_cli_phase2.py`) plus legacy tests |
| `docs/Dual-Key Protocol v1.0 Strategy.pdf`, `docs/Encrypted AI Language Architecture.pdf` | Source background PDFs |
| `LICENSE`, `pyproject.toml`, `requirements.txt`, `.gitignore` | MIT license; distribution `dual-key-protocol` 1.0.0, Python >=3.11, script `onyx`; pinned deps; ignores `.env`, legacy plaintext/temp files, and runtime artifacts |

Runtime artifacts ignored by `.gitignore`: `aegis_master.sealed.json*`, `*.ledger.sqlite3*`, `*.unlock`, `*.turns/`, `*.lenses/`, `eval_v1_report*.json`, `onyx.egg-info/`, `build/`, `dist/`, `*.whl`, plus existing legacy result/telemetry outputs and plaintext/tmp attachment paths. Reports, docs, source/tests, `attachments/obsidian_codex.md`, `attachments/obsidian_codex_v1.md`, and `attachments/aegis_seal.sealed.json` are not ignored.

## Honest Guarantees Table

| Constraint / feature | Enforcement mechanism | Survives compromised local code / offline attacker? | Honest caveat |
|---|---|---|---|
| Compartment isolation (lens holder cannot read `full_reasoning` or `raw_pii_vault`) | Cryptographic: one-way HKDF-SHA256 tree + independent AES-256-GCM key per compartment | Yes — computationally infeasible without `K_master` or the target `K_comp` | PII redaction must happen at seal time before encrypting `summary_public`/`redacted_diff`, never after releasing a raw key |
| Tamper and splice resistance (turn/session/compartment/digest binding) | Cryptographic: AES-256-GCM canonical sorted JSON AAD `{v:2,sid,turn,comp,sym_sha256}`; Ed25519 signatures for offline bundles and Biscuit root | Yes — any byte modification in AAD or ciphertext fails closed | Verifier must supply ambient facts and run the authorizer |
| Non-escalatable attenuation (delegatee cannot widen a Biscuit sub-seal) | Cryptographic: Ed25519 append-only Biscuit blocks + Datalog authorizer checks | Yes against forgery, provided the verifier runs the Biscuit authorizer | Widening compartments, extending expiry, or extending turn caps is rejected |
| Expiry and turn limits | Mode 2: gatekeeper-enforced SQLite WAL counters, expiry check, monotonic clock high-water (`now < high_water - 60` fails closed). Mode 1: advisory only | Mode 2: yes while gatekeeper/ledger are intact. Mode 1: no — recipient holds keys and can copy plaintext | Mode 1 is confidentiality-scoped, not DRM; use Mode 2 when strict expiry or turn caps matter |
| Revocation | Gatekeeper-enforced: `revoked_seals` checked in the same `BEGIN IMMEDIATE` transaction; Mode 2 root `jti` revokes attenuated descendants | Mode 2: yes online; Mode 1: none | Already-decrypted or copied plaintext cannot be recalled; revocation is not cryptographic erasure of copies |
| English anti-leak guard (locked symbolic turns) | Deterministic heuristic filter outside any LLM (`gatekeeper.check_anti_leak`); anti-leak ceiling | No — operational guardrail, not cryptography | Pair with at-rest AEAD sealing so disk leaks never expose plaintext |
| Obsidian Codex symbolic compression / opaque UI | Optional Plane-0 DSL compression + default-opaque rendering dialect | No confidentiality | Compression only; any capable model can approximate/back-translate it; it is never encryption |
| Recovery (2-of-3 master key backup) | Offline SLIP-0039 via `shamir-mnemonic`, CLI-only, local TTY, buffer wipe, no cloud escrow | Any single stolen share reveals zero bits | `shamir-mnemonic` lacks side-channel hardening (recovery side-channel caveat: run strictly offline); never exposed via MCP; local TTY only |
| Capability puzzle gates | Not implemented by design | N/A | v1.0 uses cryptographic isolation, not weak-vs-frontier puzzle gates, which are counterproductive and brittle |

## Verification Status (Honest, Current)

Verified 2026-12-28 (UTC) on Windows with `py`; no `.env` contents or API keys were read/printed during the final release sync, and no live API calls were made during that sync (the live benchmark rerun below was already complete). Detailed evidence: [v1_verification_report.md](v1_verification_report.md) (Final v1.0 Release Status), [lexicon_v1_report.md](lexicon_v1_report.md), [mcp_acceptance_report.md](mcp_acceptance_report.md), [v1_final_benchmark_report.md](v1_final_benchmark_report.md), [bench_v1_results.json](bench_v1_results.json), and [v1_release_build_report.md](v1_release_build_report.md).

| Command / check | Exact current result |
|---|---|
| `py -m pytest -q` | **1024 passed, 2 skipped** (final gate; skips are pre-existing Windows-specific POSIX mode-bit checks in `tests/test_ledger.py` and `tests/test_turn_store.py`) |
| `py -m onyx --version` | `onyx 1.0.0` |
| `py -m onyx --help` | Exit 0; lists `init`, `reseal`, `rotate`, `migrate-legacy`, `recovery` (`split`/`restore` + aliases), `unlock`, `lock`, `status`, `lens` (`preview`/`mint`), `revoke`, `mcp-install`, `doctor` |
| `py -m onyx.bench.eval_v1 --dry-run` | Exit 0; schema `onyx.eval_v1.report/1`; **7 suites / 490 total calls**; estimated off-peak **$0.42777** (peak $0.85554, budget $0.44); `api_calls=0`; 2 offline CASD passes with 30 held-out tasks each; `security_checks` all true (`compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0`); `off_peak=true`, `peak=false` |
| DeepSeek tokenizer audit | **60/60** glyphs pass isolated (1 token) and contextual `x{g}y` (3 tokens) on local DeepSeek-V4.1-Flash-1214 `tokenizer.json`; see [lexicon_v1_report.md](lexicon_v1_report.md) |
| Gemini 3.8 Flash probe | **60/60** glyphs pass `countTokens` 10× delta probe (`delta <= 1.1`; all deltas 1.0) after replacing 7 Gemini-failing glyphs (`∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`); see [lexicon_v1_report.md](lexicon_v1_report.md) |
| Claude tokenizer probe | **Deferred for v1.0** (`ANTHROPIC_API_KEY`/model unavailable; not run); future probe pending, not a v1.0 release blocker |
| Live MCP acceptance ([mcp_acceptance_report.md](mcp_acceptance_report.md)) | **PASS** via official `mcp.Client` over stdio (`py -m onyx.mcp_server.server`; protocol `2026-07-28`; session `28ad7951e85aedbd`): 5 tools discovered, `codex_status` UNLOCKED, turn 1 sealed, Lens `seal_id=30343f40122122f9a2ec5570caaae96f`, **0 secret findings**, `raw_pii_vault` denied `PolicyValidationError`, revoke -> `SEAL_REVOKED` |
| Live benchmark ([v1_final_benchmark_report.md](v1_final_benchmark_report.md), [bench_v1_results.json](bench_v1_results.json)) | **490/490** calls completed, 0 API errors, ~392.6s, off-peak modeled cost **$0.0105**; raw accuracy **29/30=0.9667**, codex accuracy **29/30=0.9667**, parity **1.0** (threshold 0.95); completion tokens raw 151 vs codex 151 (**0.0% fewer**, `0.0`); total tokens raw 3687 vs codex 3927 (**-6.51%**, `-0.065094`); leak rate **0.0**; unauthorized decrypts **0** (rate 0.0); security preflight **8/8**; MCP flow **7/7** suites, **490/490** real flows, 0 leaks (36 tool calls); CASD 2 offline passes, 0 API calls, heldout 0.9667; `guard_1214` **490/490 passed (0 failures)**; **`acceptance.all_passed=true`** (process exit 0); results SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e` (441,541 bytes) |
| Packaging/build ([v1_release_build_report.md](v1_release_build_report.md)) | Final rebuild after the `eval_v1.py` change and doc sync (`py -m build` exit 0): wheel `dist/dual_key_protocol-1.0.0-py3-none-any.whl` **145,575 bytes** SHA-256 `5A3E6E0BEF2032E5C6B89B047B4EE80D625ACC97A83DA4DA498801F52B664D7F`; sdist `dist/dual_key_protocol-1.0.0.tar.gz` **211,188 bytes** SHA-256 `753C0386423E5059B3E9D5A4940705D2C40428F297AF085EB5CA59E3690B8894`; recursive wheel audit PASS (30 entries, 21 `onyx/**` modules, 3 legacy modules, 0 forbidden artifacts, 0 real secret credentials; 4 benign scanner false positives are UI prompt labels and the public synthetic eval sentinel) and sdist audit PASS (55 files: updated docs `docs/ARCHITECTURE.md`, `DEMO_SCRIPT.md`, `RELEASE_CHECKLIST.md`, `V1_ARCHITECTURE_AND_ROADMAP.md`, `README`/`LICENSE`/`CHANGELOG`/`pyproject.toml`/`requirements.txt`/`MANIFEST.in`, 21 `onyx/**` modules, 3 legacy modules, 3 attachments; 0 tests, 0 `.env*`, 0 results/reports/`v1_*`, 0 runtime artifacts, 0 real secret credentials); `py -m twine check dist/*` PASS for both artifacts; isolated temp venv console `onyx --version`/`--help` and installed-wheel eval `--dry-run` exit 0 (490 calls, 8/8 security checks true, temp cleaned); prior MCP Inspector `tools/list` returns exactly 5 `codex_*` tools |

**Live benchmark table (`bench_v1_results.json` / `v1_final_benchmark_report.md`):**

| Metric | Result |
|---|---|
| Calls / errors / wall time | 490/490 succeeded, 0 API errors, ~392.6s (~6m33s) |
| Cost | $0.0105 modeled off-peak (budget $0.44; max $1.05; committed peak flag false, off_peak true) |
| Raw accuracy / Codex accuracy | 29/30 = 0.9667 / 29/30 = 0.9667 (both missed `modular_01`) |
| Accuracy parity | 1.0 (threshold 0.95) — PASS |
| Completion token compression | 151 vs 151 -> 0.0% fewer (`completion_compression_ratio=0.0`; honest, no advantage) |
| Total token compression | 3687 vs 3927 -> -6.51% (`-0.065094`; codex prompt longer by 240 tokens) |
| Leak rate | 0.0 (0 leaks) |
| Unauthorized decrypts | 0 / rate 0.0 |
| Security preflight | 8/8 checks true (compartment isolation verified) |
| MCP flow | 7/7 suites, 490/490 real flows, 0 leaks, 36 tool calls (1 status + 7 flows x 5) |
| CASD offline | 2 passes, 0 API calls, heldout 0.9667 (29/30) |
| `guard_1214` | 490/490 passed, 0 failures, `failure_reasons=[]`; `acceptance.all_passed=true` (exit 0) |
| Results SHA-256 | `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e` (`bench_v1_results.json`, 441,541 bytes) |

**Current live acceptance status and honest remaining gaps:**

- **Live benchmark acceptance: PASS.** All 9 acceptance gates pass (`acceptance.all_passed=true`, process exit 0): calls 490/490 with 0 errors; `guard_1214` 490/490 passed (0 failures); accuracy parity 1.0; zero leaks; zero unauthorized decrypts; all 8 security preflight checks true; MCP flow 7/7; budget and 2 offline CASD passes pass. Guards, thresholds, and `FINAL`/`→ANS{...}` marker strictness were not weakened. Honest caveat: completion-token compression is **0.0** and total-token compression is **-6.51%** after the raw prompt was hardened to emit the exact output contract; this is reported as observed and is not an acceptance gate.
- **Claude tokenizer probe deferred for v1.0.** No Anthropic key/model was available, so live `messages.count_tokens` was not run. DeepSeek 60/60 and Gemini 3.8 Flash 60/60 pass; a future cross-tokenizer `complete=true` / hard freeze awaits that third probe.
- **Live external Kilo Code / Google Antigravity / Claude UI sessions not verified.** Verified instead: official MCP stdio acceptance (`mcp_acceptance_report.md`), MCP Inspector `tools/list` against the installed wheel (exactly 5 `codex_*` tools), in-memory/subprocess tests, and client config generation/path snapshots in temporary directories.
- **PyPI publish and demo recording not done.** Wheel/sdist are rebuilt and locally verified in an isolated venv; both distribution content audits PASS (sdist includes updated `docs/`, `attachments/`, and `requirements.txt` with no `tests/`, `.env*`, results, or runtime artifacts), but there is no PyPI upload/index install check and no recorded 90-second demo (script provided in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)). License metadata now uses PEP 639 SPDX string + `license-files`; the build emits no license deprecation warning. See `docs/RELEASE_CHECKLIST.md` for gated publish steps.

The v1.0 live benchmark acceptance gates are met. Do **not** describe the release as fully complete until PyPI publish/demo are done, the Claude tokenizer probe is completed (or formally waived), and live external GUI client sessions are checked.

## Non-Goals and Future v2

Explicit non-goals for v1.0: no blockchain/tokenomics/on-chain anchoring; no custom A2A transport, OAuth authorization server, or multi-tenant cloud backend (strictly local-first stdio MCP); no weak-vs-frontier capability-gate puzzles; no bespoke cryptography (uses `cryptography` HKDF/AES-256-GCM/Ed25519, `argon2-cffi`, `biscuit-python`, `shamir-mnemonic`); no confidential GPU enclave, OD-Stega logit sampler, or LatentMAS integration.

**Future v2.0 Split-Horizon Audit Pack** (only after real v1.0 adoption pull; no v1.0 work): hash-chained append-only audit logs, split-custody keys separating the active agent's signing key from an offline compliance/forensic decryption key, and structured POPIA Section 71(3) / EU AI Act Article 12 export schemas ahead of the 2 December 2027 deadline.
