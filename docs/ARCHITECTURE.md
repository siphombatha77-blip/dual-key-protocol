# Onyx v1.0 (Dual-Key Protocol) — Architecture

Status: **Onyx v1.0 implementation architecture** (current) with the historical
v0.1 specification retained below for legacy modules. Product positioning and
strategy are in `README.md` and `docs/V1_ARCHITECTURE_AND_ROADMAP.md`; exact
verification results and open blockers are in `README.md` and
`v1_verification_report.md`.

**Current naming (v1.0).** Product **Onyx**; CLI `onyx` (`py -m onyx`); Python
package `onyx/`; distribution `dual-key-protocol` (1.0.0, Python `>=3.11`,
console script `onyx = onyx.cli:main`, MIT); capability format **Aegis Seal
v2**; public symbolic dialect **Obsidian Codex** (`attachments/obsidian_codex.md`
legacy v0.1, frozen v1 candidate files `onyx/codex/lexicon_v1.py` +
`attachments/obsidian_codex_v1.md`); attenuated
view keys **Lenses** (Mode 1 offline view-key bundles / Mode 2
gatekeeper-mediated Biscuit sub-seals); default vault
`aegis_master.sealed.json`; default ledger `<vault>.ledger.sqlite3`. Legacy v0.1
root modules (`gatekeeper.py`, `sealing.py`, `bench.py`, `drift_bench.py`,
`tool_relay.py`, `lexicon_audit.py`, `rotation_audit.py`) and demo fixtures
remain for compatibility and are still tested.

**Confidentiality boundary.** Confidentiality lives in Aegis Seal v2
cryptography plus deterministic gatekeeper policy/ledger. Obsidian Codex is
optional context compression and a default-opaque UI dialect, **not**
encryption and not a confidentiality boundary. No capability-gate puzzles exist.

## Onyx v1.0 implementation status

### `onyx/crypto/vault.py` — Aegis Seal v2 master vault and legacy migration

- Envelope: `version: 2`, `type: "onyx-aegis-seal-master"`, `seal:
  "argon2id-aes256gcm-v2"`, outer non-secret `sid`, `kdf`, `cipher`. KDF is
  Argon2id (`argon2-cffi` low-level API): `m=65536` KiB (64 MiB), `t=3`, `p=4`,
  `hash_len=32`, `type="ID"`, version `19`, random 16-byte salt. Cipher is
  AES-256-GCM with random 12-byte nonce and 16-byte tag; base AAD is
  `b"onyx:aegis-seal:v2"` (vault envelopes bind `:sid=<sid>`). Payload is
  canonical JSON `{v:2, sid, k_master (base64 32B), created_utc}`.
- Strict fail-closed validation: exact key sets, no duplicate JSON keys, unknown
  versions/algorithms/KDF parameters rejected, generic authentication errors,
  mutable key/payload buffers wiped, atomic same-directory temp-write + fsync +
  `os.replace` (mode `0o600` where supported). Plaintext is rejected.
- Legacy v0.1 scrypt envelopes (`version:1`, `type:
  "dual-key-sealed-capability"`, `seal:"scrypt-aes256gcm-v1"`, AAD
  `dual-key:aegis-seal:v1`) are read-only and migrated only explicitly via
  `migrate_legacy_v1_file` / `onyx migrate-legacy`, with an allowlist of scrypt
  parameters `(N=2**15, r=8, p=1, dklen=32)` and `(N=2**17, r=8, p=1,
  dklen=32)`. No auto-downgrade.

### `onyx/crypto/keytree.py` — derivation tree and compartment AEAD

- Five canonical compartments in order: `meta_audit`, `summary_public`,
  `redacted_diff`, `full_reasoning`, `raw_pii_vault`.
- HKDF-SHA256 labels: `K_session = HKDF(K_master, info="session:"+sid)`;
  `K_epoch = HKDF(K_session, info="epoch:"+str(turn//10))`;
  `K_comp = HKDF(K_epoch, info="comp:"+name)`; all keys 32 bytes.
- Per-compartment AES-256-GCM: 12-byte random nonce, 16-byte tag, canonical
  sorted JSON AAD `{"comp":...,"sid":...,"sym_sha256":...,"turn":...,"v":2}`
  (UTF-8, `sort_keys=True`, separators `(",",":")`). `sym_sha256` is SHA-256 of
  the turn's symbolic Obsidian Codex payload. Turn swapping, session/compartment
  swaps, digest mutation, sibling-compartment decryption, and wrong-epoch attempts
  fail closed. Envelope keys: `{v, comp, turn, nonce, ct}`; turn record keys:
  `{v, turn, sym_sha256, compartments}`.

### `onyx/crypto/biscuit_policy.py` — Lenses (Mode 1 and Mode 2)

- **Mode 2 (`biscuit`)**: Ed25519-signed `biscuit-python` root token with
  Datalog facts `session(...)`, `allowed_compartment(...)`, `exp_utc(...)`,
  `max_turns(...)`, `jti(...)`; root key derived from `K_master` via
  HKDF-SHA256 info `onyx:biscuit:root-sign`. No raw compartment keys enter the
  token; claims are public. Append-only attenuation blocks add `narrowed(...)`,
  `narrowed_exp(...)`, `narrowed_max_turns(...)` and advisory
  `attenuated_jti(...)`; the authorizer rejects compartment widening, expiry
  extension, and turn-limit extension. Verifier supplies ambient facts
  `requested_compartment`, `expected_session`, `now_utc`, `turn`; the
  authoritative seal identity is the root `jti`.
- **Mode 1 (`offline_bundle`)**: signed canonical JSON bundle (version 1, mode
  `offline_bundle`) containing derived per-turn `K_comp` keys for allowed
  compartments only; `K_master` is never stored. Sensitive compartments
  (`full_reasoning`, `raw_pii_vault`) are forbidden unless explicit
  `include_sensitive=True` (CLI/MCP reject them for offline bundles). Optional
  wrapping uses the v0.1 scrypt envelope. Expiry and turn caps are advisory
  only; there is no online revocation.

### `onyx/state/ledger.py` — SQLite WAL ledger

Every connection applies `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`,
`PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`; schema version
`user_version=1`; every admission/revocation/clock check runs in one
`BEGIN IMMEDIATE` transaction and commits or rolls back atomically. Busy/IO
errors fail closed. File mode `0o600` is best-effort on POSIX; on Windows POSIX
mode bits are not enforced (place the ledger in an owner-only directory or apply
a restricted ACL). Exact schema:

```sql
CREATE TABLE clock_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    high_water_utc INTEGER NOT NULL
);
CREATE TABLE seals (
    seal_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('master', 'biscuit', 'offline_bundle')),
    allowed_compartments TEXT NOT NULL,
    max_turns INTEGER NOT NULL,
    turns_used INTEGER NOT NULL DEFAULT 0,
    last_turn_index INTEGER NOT NULL DEFAULT -1,
    exp_utc INTEGER NOT NULL,
    created_utc INTEGER NOT NULL
);
CREATE TABLE consumed_nonces (
    jti TEXT PRIMARY KEY,
    seal_id TEXT NOT NULL REFERENCES seals(seal_id),
    consumed_utc INTEGER NOT NULL
);
CREATE TABLE revoked_seals (
    seal_id TEXT PRIMARY KEY,
    revoked_utc INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);
```

Clock rollback beyond 60 seconds (`now_utc < high_water_utc - 60`) raises
`ClockRollbackError` with message prefix `ERR_CLOCK_ROLLBACK`. `jti` is
single-use across seals; `turn_index` is strictly increasing per seal;
`turns_used >= max_turns` is rejected; revoked seals fail closed; legacy v0.1
JSON `SessionLedger` files can be imported explicitly.

### `onyx/crypto/recovery.py` — SLIP-0039 2-of-3 recovery

Splits the 32-byte `K_master` into three 33-word SLIP-0039 mnemonic cards
(threshold 2, single group) via `shamir-mnemonic`; any two (or all three) restore
`K_master`. Cards print index, threshold, non-secret 12-hex set fingerprint
(SHA-256 domain `onyx-slip39-set-v1`), and vault ID. CLI-only: never imported or
exposed by the MCP server; requires both stdin and stdout to be local
interactive TTYs for card emission; wipes mutable key/recovery buffers; no files,
logs, cloud escrow, or backdoor. `shamir-mnemonic` lacks side-channel hardening
(recovery side-channel caveat: run strictly offline).

### `onyx/mcp_server/` — local stdio front door

- `server.py`: official `mcp>=2.3.0` `MCPServer`, stdio transport (`py -m
  onyx.mcp_server.server`). Exactly five typed tools: `codex_status()`,
  `codex_seal_turn(session_id, symbolic_payload, compartments)`,
  `codex_render_view(session_id, turn_index, subseal_ref=None)`,
  `codex_mint_subseal(session_id, compartments, ttl_minutes, max_turns,
  mode="biscuit")`, `codex_revoke_seal(seal_id, reason="")`. No tool schema
  accepts a passphrase or raw key. Stdout is reserved for JSON-RPC; logs go to
  stderr through `SecretScrubbingFilter`/`SecretScrubbingFormatter`. Rendered
  compartment text is wrapped in non-instruction delimiters
  `<onyx:untrusted_view_data>...</onyx:untrusted_view_data>` with embedded
  delimiter escaping. Sub-seal files on disk are strict JSON version 1 (`biscuit`
  or `offline_bundle`), written atomically mode `0o600`; secret values stay out
  of receipts. Missing/expired unlock yields structured `LOCKED_OUT_OF_BAND`.
  Path overrides: `ONYX_VAULT`, `ONYX_LEDGER`, `ONYX_TURNS`, `ONYX_SUBSEALS`;
  defaults `<vault>`, `<vault>.ledger.sqlite3`, `<vault>.turns`,
  `<vault>.lenses`.
- `keyring_bridge.py`: unseals v2 vault locally, generates a random 64-char
  lowercase hex handle (asserted `len(handle.encode("utf-16-le")) <= 512`; 128
  bytes, far below Windows Credential Manager's 2,560-byte cap), stores only the
  handle in the OS keyring (`onyx` / `unlock_handle`), and caches `K_master` in
  `<vault>.unlock` encrypted with AES-256-GCM under an HKDF-SHA256 KEK derived
  from the handle (`info="onyx:unlock-handle:v1"`, AAD
  `b"onyx:unlock-cache:v1"`). TTL defaults to 30m (max 86400s); expiry/corruption
  fails closed; `lock` clears handle and cache. Passphrases/keys/handles never
  appear in status or logs.
- `installer.py`: verified config matrix. Kilo Code: `~/.config/kilo/kilo.jsonc`
  / `.kilo/kilo.jsonc`, top-level `"mcp"`, entry `"type":"local"`,
  `"command":[...]`, `"environment":{...}`, `"timeout":30000`. Claude:
  `~/.claude.json`, `.mcp.json`, Windows
  `%APPDATA%\Claude\claude_desktop_config.json`, top-level `"mcpServers"` with
  `"command"` string, `"args"`, `"env"`; registration helper
  `claude mcp add --transport stdio onyx -- <abs command>`. Antigravity:
  `~/.gemini/config/mcp_config.json` (Windows
  `%USERPROFILE%\.gemini\config\mcp_config.json`) or workspace
  `.agents/mcp_config.json`, top-level `"mcpServers"`; defaults global.
  Commands are absolute executable paths; installer merges without disturbing
  unrelated keys and supports `--dry-run`.

### `onyx/state/turn_store.py` — sealed turn artifacts

Per-session strict canonical JSON at `<dir>/<session_id>/turn_<n>.json` with
exact keys `{version:1, session_id, turn, sym_sha256, recorded_utc,
compartments}` where each compartment is the AEAD envelope `{v, comp, turn,
nonce, ct}`. Rejects path traversal, duplicate/unknown keys, mismatched
session/turn/compartment, and non-canonical base64. No plaintext, raw keys, or
passphrases are stored. Files written atomically mode `0o600`.

### `onyx/codex/` — anti-leak, frozen lexicon, tokenizer audit

- `anti_leak.py`: Plane-0 validation (printable ASCII + `\n\r\t` + audited v1
  lexicon glyphs; rejects Plane-1/four-byte, zero-width/Cf, control, and
  non-lexicon code points); locked-turn leak check delegates to
  `gatekeeper.check_anti_leak`; `wrap_untrusted_data`/`unwrap_untrusted_data`
  delimiters; `redact_secret`.
- `lexicon_v1.py`: frozen v1 candidate table of 60 BMP glyphs, 23 canonical core
  operators, tier counts `ascii=18` (1-byte), `greek=26` (2-byte bucket: 5 core
  2-byte operators + 21 Greek), `math=16` (3-byte), the old-to-new map for the
  16 disqualified v0.1 glyphs, and `V1_GEMINI_REPLACEMENTS` for the 7
  Gemini-failing math glyphs (`∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`).
- `lexicon_audit.py`: defaults to the v1 lexicon. Local DeepSeek exact probe
  asserts isolated length 1 and contextual `x{g}y` length 3. Anthropic
  `messages.count_tokens` (default `claude-opus-5-6`) and Gemini
  `models.countTokens` (default `gemini-4-neon`) use 10x differential probes
  accepting average <= 1.1 tokens/glyph. Produces deterministic JSON reports and
  a non-mutating pruning plan; optional `tokenizers` dependency (verified with
  `tokenizers==0.23.3`; 1.x API is incompatible). Latest live results:
  DeepSeek-V4.1-Flash-1214 60/60 isolated+contextual; Gemini 3.8 Flash 60/60
  (10x delta); Anthropic pending (no key), so `complete=false`.

### `onyx/bench/eval_v1.py` — off-peak evaluation harness

7 suites / 490 calls: `short_prompt_1214_guard` (30), `raw_vs_codex_parity` (30),
`raw_baseline_30` (30), `drift_stability_200` (200),
`compartment_isolation` (50), `leak_resistance` (50), `end_to_end_session` (100).
Model `DeepSeek-V4.1-Flash-1214`; token assumptions 3,200 prompt / 1,000 cached /
900 completion; off-peak rates $0.15 uncached / $0.003 cached / $0.60 output per
1M; modeled **$0.42777 off-peak** ($0.85554 peak), hard budget $0.44, acceptance
max $0.45. Peak windows: Mon–Fri `[01:00, 04:00)` and `[06:00, 10:00)` UTC,
excluding holidays; `--live` refuses peak unless `--allow-peak`. Two offline CASD
distillation passes with 30 held-out tasks each and zero API calls. Includes the
1214 short-prompt regression guard (prompt > 28 tokens or thinking enabled,
explicit schema, clean output slot, FINAL marker), secret-output scanning, and
atomic JSON report output. Suite prompts instruct the exact output contract
(explicit schema, example `FINAL: 42` / `→ANS{42}`, single-line-only); guard
tolerance and acceptance thresholds are unchanged. Latest live rerun
(2026-12-28, `deepseek-flash`, off-peak): 490/490 calls, 0 errors, 0 leaks,
0 unauthorized decrypts, accuracy parity 1.0, `guard_1214` 490/490 (0
failures), `acceptance.all_passed=true`; honest token compression: completion
0.0% and total -6.51%.

### `onyx/cli.py` — operator CLI and safe terminal UX

Commands: `init`, `reseal`, `rotate`, `migrate-legacy`, `recovery split` /
`recovery restore` (aliases `recovery-split` / `recovery-restore`), `unlock`,
`lock`, `status`, `lens preview`, `lens mint`, `revoke`, `mcp-install`,
`doctor`. Passphrases come from local `getpass`, `--password-file` (single line;
trailing newline stripped, spaces preserved), or `--generate-passphrase` on a
local TTY; no `--password` flag exists. Generated/interactively entered
passphrases print a bold Local Terminal Confirmation Box (exact passphrase,
character count, whitespace warning) only on a local TTY; non-TTY/piped output
is refused. Recovery cards are strictly local-TTY. `lens preview` reports exact
compartments, withheld compartments, TTL, turn cap, enforcement semantics, and
warnings before minting. `doctor` performs offline vault/ledger/legacy/temp-file
checks; `lock` clears keyring handle + sidecar cache.

### Verification pointers and current blockers

- Deterministic validation (2026-12-28 final gate): `py -m pytest -q` -> **1024 passed, 2 skipped** (Windows POSIX mode-bit skips in `tests/test_ledger.py` and `tests/test_turn_store.py`); `py -m onyx --version` -> `onyx 1.0.0`; `py -m onyx --help` exit 0; `py -m onyx.bench.eval_v1 --dry-run` -> exit 0, 7 suites / 490 calls, off-peak estimate $0.42777, `api_calls=0`, 2 offline CASD passes, all `security_checks` true (`compartment_isolation_verified=true`, `unauthorized_decrypts=0`, `secret_leaks=0`, all 8 preflight checks true).
- Tokenizer audit: DeepSeek-V4.1-Flash-1214 **60/60** isolated+contextual; Gemini 3.8 Flash **60/60** `countTokens` 10x delta (all deltas 1.0) after replacing the 7 Gemini-failing glyphs (`∧ ≡ ∩ ∪ ⊕ ∴ ⊥` -> `⋅ ≈ ∣ ∑ ∆ √ ↓`; see `lexicon_v1_report.md`). The Claude/Anthropic `messages.count_tokens` probe is **deferred for v1.0** (no key/model); any earlier "Anthropic pending / complete=false" note in this document is superseded for v1.0 by that explicit deferral.
- Live MCP acceptance (`mcp_acceptance_report.md`): **PASS** over official stdio MCP (`py -m onyx.mcp_server.server`; protocol 2026-07-28; session `28ad7951e85aedbd`); 5 tools discovered; `codex_seal_turn` turn 1; `codex_mint_subseal` Lens `30343f40122122f9a2ec5570caaae96f`; 0 secret findings; `raw_pii_vault` denied (`PolicyValidationError`); revoke -> `SEAL_REVOKED`.
- Live benchmark (`bench_v1_results.json`, `v1_final_benchmark_report.md`): **490/490** calls, 0 API errors, ~392.6s, off-peak modeled **$0.0105**; raw accuracy 29/30=0.9667 and codex accuracy 29/30=0.9667, accuracy parity 1.0 (threshold 0.95); completion tokens 151 vs 151 -> 0.0% fewer (`0.0`); total tokens 3687 vs 3927 -> -6.51% (`-0.065094`); leak rate 0.0; unauthorized decrypts 0/rate 0.0; security preflight 8/8; MCP flow 7/7 suites, 490/490 real flows, 0 leaks (36 tool calls); CASD 2 offline passes, 0 API calls, heldout 0.9667; `guard_1214` **490/490 passed (0 failures)**; **`acceptance.all_passed=true`** (exit 0); results SHA-256 `a0f00ba7f718281a71f2c8e331a5944b097faf5f2e14785554f89fb80521974e`.
- Packaging (`v1_release_build_report.md`): final wheel/sdist rebuilt after the `eval_v1.py` change and doc sync; wheel `dist/dual_key_protocol-1.0.0-py3-none-any.whl` 145,252 bytes SHA-256 `395A7FD8E7B70038EB3677383594E25E869C3DED1C3D66203ABF11ECDF7B6C54`; sdist `dist/dual_key_protocol-1.0.0.tar.gz` 208,128 bytes SHA-256 `0A3829CE8068BA2A836510B39C455C3F1F2C369D672F2D658AF3AF6481E5D6EA`; recursive content audits PASS with zero secrets/tests/results/runtime artifacts (updated docs/MANIFEST included in sdist); `py -m twine check dist/*` PASS; isolated temp-venv console `onyx --version`/`--help` and installed-wheel eval dry-run pass (490 calls, 8/8 security checks true); MCP Inspector `tools/list` 5 `codex_*` tools pass.
- **Remaining gaps (honest):** PyPI publish and demo recording not done; Claude tokenizer probe deferred for v1.0; live external Kilo Code / Antigravity / Claude UI sessions not verified; `project.license` TOML deprecation warning remains. Live benchmark acceptance now passes all gates (previous 3/490 `guard_1214` residual resolved in the rerun). See `README.md`, `v1_verification_report.md` (Final v1.0 Release Status), `lexicon_v1_report.md`, `mcp_acceptance_report.md`, `v1_final_benchmark_report.md`, `v1_release_build_report.md`, and `docs/DEMO_SCRIPT.md`.

## Historical v0.1 architecture (Dual-Key Protocol v0.1)

The sections below (1–14) are the original v0.1 architecture and remain
normative for the legacy root modules and fixtures. Earlier "Attachment A/B"
report names map to Obsidian Codex / Aegis Seal respectively; the legacy sealed
Aegis Seal envelope is specified in section 14.
## 1. North Star, Problem, Vision, and Endgame

**North Star.** A deterministic dual-key protocol with a human-opaque symbolic
DSL, verifiable exact math, strong anti-leak and capability controls, and
CASD/GEPA-ready telemetry, evaluated against a safe `deepseek-flash` baseline.

**Problem.** Models default to verbose natural-language reasoning that is
expensive in tokens, easy to leak across trust boundaries, and hard to verify
mechanically. Naive character ciphers and float-based "encryption" schemes are
fragile, unverifiable, and sometimes indistinguishable from covert-channel or
monitor-evasion tooling.

**Vision.** Separate symbolic reasoning from human-readable rendering. The model
works in a compact, readability-relaxed symbolic intermediate representation
(SKDSL) whose operator meanings rotate each turn by exact modular arithmetic.
All security decisions — key reconstruction, token validation, scope
enforcement, anti-leak checks, and output rendering — happen in deterministic
Python outside the model. Obsidian Codex (Attachment A; persistent symbolic
runtime) and the password-sealed Aegis Seal (Attachment B; ephemeral capability
token) form a two-key trust boundary: either alone is insufficient, and only
public rendering metadata ever reaches the model.

**Endgame.** A measured, offline-validated dual-key protocol with reproducible
benchmarks and structured telemetry that supports later evidence-backed prompt
evolution, multi-turn drift testing, and larger validation suites. For v0.1,
MCP key-vaults, A2A handoffs, OD-Stega/logit steganography, and hardware
sidebands remain explicitly out of scope.

## 2. Six Non-Negotiable Invariants

1. **No character-level ciphers; readability-relaxed semantic compression.**
   SKDSL compresses reasoning into predicate-argument graphs and short bindings.
   It is a transparent symbolic DSL, not a stealth cipher.
2. **Exact integer math only.** Operator rotation is a discrete affine
   permutation over Z_23 (`index -> (a*index + b) mod 23` with `gcd(a,23)=1`).
   No floating-point chaotic maps. Secret sharing uses GF(257) integer
   arithmetic.
3. **Out-of-model security.** All security logic lives in deterministic Python
   `gatekeeper.py`: GF(257) Shamir (2,2) reconstruction, TTL/nonce/scope/turn
   checks, and anti-leak filtering. Security is never delegated to soft prompt
   rules.
4. **Plane-0 BMP symbols only.** The lexicon is 60 symbols in exact encoding
   tiers: 23 one-byte ASCII core operators, 21 two-byte Greek variables and
   predicates, and 16 three-byte logic/relational/arrow primitives. Zero
   Plane-1 glyphs and zero-width characters.
5. **Clean transparent framing.** Obsidian Codex (Attachment A) is presented as
   a symbolic compression DSL and gated-rendering protocol. It is never framed
   or used as covert monitor evasion.
6. **Model and message contract.** Target `deepseek-flash` at
   `https://api.deepseek.com` (with explicit `DEEPSEEK_MODEL`/`--model`
   override). Keep Obsidian Codex (Attachment A) static at the start of the
   system prompt so prompt-cache prefixes hit. Preserve any returned `reasoning_content` in
   message history for future multi-turn/tool-call support; in single-turn
   benchmark runs it is recorded, not sent back.

## 3. Dual-Plane Architecture

### 3.1 Semantic Plane

- **SKDSL (BabelTele-style DSL).** A compact symbolic intermediate
  representation for multi-step reasoning, defined by Obsidian Codex
  (Attachment A). Tier 1 operators are indexed 0..22 in canonical order.
- **Z_23 operator rotation.** On each turn, the gatekeeper derives deterministic
  affine parameters from the session secret, nonce, and turn number, rotating
  the 23 operator meanings. The surface meaning of operators is therefore not
  fixed across turns; the gatekeeper's turn key restores canonical meanings.
- **Locked output contract.** Default replies are SKDSL only and end with
  `→ANS{<value>}`. No English prose is part of the default mode.

### 3.2 Control and Security Plane

Deterministic `gatekeeper.py` performs all enforcement:

- **Shamir (2,2) over GF(257).** A session secret is split per byte into Share A
  (stored in Obsidian Codex / Attachment A) and Share B (stored in the
  password-sealed Aegis Seal / Attachment B). Share A alone carries no
  information about the secret; reconstruction requires both shares and
  validation of the Aegis Seal's nonce, TTL, turn limit, and allowed scope.
- **Capability validation.** Nonce match, issuance/TTL window, turn limit,
  allowed scopes, schema validity, and share consistency are checked before any
  unlock grant is issued.
- **Anti-leak filter.** Default-path (Key-A-only/locked) output is checked for
  plain-English leakage against a configured ceiling (default 5%).
- **Rendering and redaction.** Unlocked rendering is authorized only for a
  granted scope and is filtered/redacted before display.
- **Telemetry.** Structured JSONL records capture protocol version, grammar and
  prompt hashes, token usage, latency, leak metrics, failure class, and
  authorization status for later offline CASD/GEPA-style analysis.

### 3.3 Obsidian Codex vs Aegis Seal Trust Boundary (formerly Attachment A/B)

| | Obsidian Codex (Attachment A, persistent runtime) | Aegis Seal (Attachment B, password-sealed ephemeral capability) |
|---|---|---|
| Contains | Public SKDSL grammar, lexicon, output contract, and Share A metadata | Share B, nonce, issuance/TTL, turn limit, allowed scopes, redaction mask, anti-leak ceiling, public rendering schema, inside a password-sealed envelope |
| Lifetime | Static across a session; kept byte-identical at the start of the system prompt for prompt caching | Per-session/per-grant; short TTL and bounded turns; minted fresh with CSPRNG and sealed with a passphrase |
| Prompt eligibility | Full Obsidian Codex body may be in the prompt; the gatekeeper metadata block is not trusted as a security boundary | Only `rendering_schema` and non-secret authorization status may enter an unlocked prompt |

**Critical rule:** Share B and the reconstructed session secret must never enter
a model prompt, message history, transcript, result file, or stdout. Only
Share A (as the Obsidian Codex runtime attachment) and non-secret Aegis Seal
rendering metadata are model-visible.

## 4. v0.1 Protocol State Header

The gatekeeper appends a compact, checksummed metadata header immediately after
the static Obsidian Codex (Attachment A) system text:

```
#DK1|<nonce8>|t=<turn>[/<max>]|g=<grammar8>[|s=<scope>]|c=<crc32hex>
```

- `#DK1` — protocol tag (v0.1).
- `<nonce8>` — 8-hex fingerprint of the session nonce.
- `t=<turn>[/<max>]` — current turn index and optional maximum turns.
- `g=<grammar8>` — short 8-hex grammar fingerprint (SHA-256 of the normalized
  Obsidian Codex (Attachment A) DSL body with the
  `<!-- dual-key-share-a ... -->` metadata block stripped and line
  endings/outer whitespace normalized).
- `s=<scope>` — optional granted scope, present only when authorized.
- `c=<crc32hex>` — CRC32 over all preceding header fields.

Placement rules:

- Obsidian Codex (Attachment A) remains byte-identical at the very start of the
  system prompt; the header is appended after it (and after any Obsidian Codex
  static text), never before it, preserving prompt-cache hits.
- The header is ASCII-only and deterministic. Obsidian Codex must instruct the
  model to treat it as metadata and never repeat it in replies.
- The gatekeeper verifies tag, nonce fingerprint, turn index, and grammar
  fingerprint; checksum or field mismatch raises a typed `StateHeaderError`.
  Tampering with a header (for example the turn number) is rejected before the
  reply is accepted.
- The header anchors protocol version, turn, nonce fingerprint, grammar
  fingerprint, and checksum across turns to detect prompt/protocol drift.

## 5. Anti-Leak and Render-Guard Design

All checks are deterministic Python; prompt instructions are not relied upon.

### 5.1 Locked-path anti-leak

`check_anti_leak` scans ASCII runs:

- **Word-ratio rule.** For ASCII runs of length >= 2, `ratio = hits / total`
  against the active word set; output leaks when `ratio > ceiling` (the
  Aegis Seal / Attachment B ceiling, default `0.05`). Existing fields (`ratio`, `hits`,
  `total`, `ceiling`, `leaked`) are preserved.
- **Unknown-ASCII rule.** Any ASCII run of length >= 3 whose lowercase form is
  neither in the active word set nor in the reserved allowlist (`ANS`) marks the
  report leaked regardless of ratio. This catches arbitrary English words
  missing from the embedded wordlist while permitting `→ANS{...}`.
- `enforce_anti_leak` raises `LeakDetectedError` with the report; a
  gatekeeper-blocked reply counts as incorrect and leaked in benchmark results.

### 5.2 Unlocked render guard

For an authorized Aegis Seal (Attachment B) grant:

1. Split the reply at the last occurrence of the granted final marker
   (for example `FINAL:`); a missing marker is a render-policy failure.
2. Verify the pre-final reasoning prefix contains no English prose via the
   anti-leak check.
3. Enforce the granted scope (`final_answer_only`): English rendering is allowed
   only in the final answer, not in intermediate reasoning or extra prose.
4. Apply the Aegis Seal `redaction_mask` to the rendered output.
5. Return a structured result containing rendered text, violations, blocked
   status, and a redaction summary; missing marker or scope violation produces
   a typed `RenderPolicyError`.

The guard operates only on decoded/rendered output; it never reconstructs or
exposes key material.

## 6. Demo-Only Warning

The committed `attachments/obsidian_codex.md` and
`attachments/aegis_seal.sealed.json` pair (formerly
`attachments/attachment_a.md` and `attachments/attachment_b.json`) uses
**known demo shares**, a fixed demo nonce (`demo-session-2026-12-27`), and a
long TTL (one year). The sealed demo Aegis Seal is protected by an owner-held
passphrase that is not stored in the repository or documentation; tests use a
test-only passphrase defined in `tests/conftest.py` that must never be reused
for real sessions. The legacy plaintext attachment paths are removed and
gitignored so they cannot be re-added accidentally. These fixtures exist only
for offline tests, dry runs, and reproducible fixture checks. They provide no
production security and must not be used for live sessions.

Production or any non-demo session must mint a fresh session with CSPRNG
material (32-byte secret, independent shares, random nonce, fresh
`secret_sha256`, short TTL, bounded turns) through the deterministic
`gatekeeper.py mint-session` path, supplying its own passphrase via
`DUAL_KEY_PASSWORD`, `--password-file`, or an interactive prompt. The mint path
writes Obsidian Codex and a password-sealed Aegis Seal and never writes
plaintext Attachment B. The raw secret and Share B must never be written to
prompts, logs, or stdout, and generated session files must not be committed to
the repository. `.env` and benchmark result/telemetry outputs are also never
printed, committed, or shared; avoid storing production secrets in `.env` if
avoidable.

## 7. v0.1 Scope and Validation

- Deterministic core (Shamir (2,2), Z_23 permutation, Aegis Seal / Attachment B
  checks, anti-leak, lexicon audit) and offline tests validate before any live
  API call.
- Offline gate: `pytest`, `lexicon_audit.py` (`PASS`), attachment validation,
  `bench.py --dry-run`, and minted-session validation.
- Live evaluation targets `deepseek-flash` with raw, locked, and unlocked arms,
  incremental checkpoints, structured telemetry, and no silent model fallback.
- Out of scope for v0.1: multi-turn/tool-call live runs, larger validation
  suites, MCP key-vaults, A2A handoffs, OD-Stega/logit steganography, and
  hardware sidebands. `reasoning_content` is preserved to keep those paths open.

## 8. Multi-Turn Relay, Replay Protection, and Drift Harness

- **SessionLedger replay protection.** `gk.SessionLedger(path=None)` records
  consumed turns per nonce. `authorize_english(..., ledger=ledger)` consumes the
  requested turn only after all token, share, scope, and time checks pass, so
  failed authorizations never mutate ledger state. Turns must be sequential from
  1 without duplicates or gaps; replays, out-of-order turns, and turn-limit
  violations raise `TurnReplayError`/`TurnLimitError`, while malformed ledger
  files raise `LedgerFormatError`. The default ledger is in-memory; optional
  `--ledger PATH` persists only `{version, nonces: {nonce: [turns...]}}` with
  atomic replacement and never stores shares, secrets, or prompts. Dry runs
  always use a fresh in-memory ledger and never write or mutate a persistent
  ledger path.
- **Multi-turn relay/drift harness.** `drift_bench.py` runs three hardcoded
  3-turn scenarios (`chain_arith`, `chain_algebra`, `chain_units`) across the
  raw, locked, and unlocked arms with a continuous global turn counter 1..9.
  History resets between scenarios; each call sends
  `[system] + history + [current user prompt]`. Locked and unlocked system
  prompts begin with byte-identical Obsidian Codex (Attachment A) followed by
  the checksummed `#DK1` state header anchored to the global turn; unlocked
  headers include the granted scope and `max_turns`, plus non-secret
  authorization status and the public rendering schema. Before every model
  call, prompts are verified with `bench.verify_prompt_state_header`, exact
  Obsidian Codex (Attachment A) prefix checks, and checks that `share_b` and
  the reconstructed secret never enter a prompt.
- **History and reasoning policy.** Only assistant response content enters
  history; `reasoning_content` is never resent in messages. It is preserved in
  result records and telemetry (secret-redacted for the unlocked arm) for future
  multi-turn/tool-call support. On a per-turn API or authorization error the
  harness records `api_error`/`auth_error` and still appends the user prompt
  plus the available assistant content (or `""`) so later turns keep
  deterministic prompt structure and the run continues.
- **Drift metrics.** Per-arm summaries report runs, errors, accuracy,
  `final_accuracy` (correct turn-3 records divided by scenario count),
  `turn_accuracy` for turns 1..3, `drift_events`/`drift_rate` (turn 1 compliant,
  meaning `correct` for raw and `symbolic_compliant` for locked/unlocked, with
  at least one later turn non-compliant or `failure_class != "none"`),
  `failure_counts`, token/cache totals, and locked `leak_rate`/
  `mean_leak_ratio`. Results checkpoint to `drift_results.json` after every
  record (`status: in_progress`, then `complete`), and telemetry appends to
  `drift_telemetry.jsonl`.
- **Offline gate.** `drift_bench.py --dry-run` validates attachments, prompt
  builds across all arms/scenarios/turns, state headers, Obsidian Codex
  (Attachment A) prefixes, absence of `share_b`/secret in prompts, and
  sequential in-memory ledger use; it performs no API calls and writes no
  result, telemetry, or ledger files.

### 8.1 Stress drift suite and ephemeral minted sessions

- **Suites.** `drift_bench.py` exposes `SUITES = {"standard": ..., "stress": ...}`
  with `get_suite(name)` / `scenarios_for_suite(name, limit)`. `standard`
  preserves the original 3 scenarios x 3 turns (`SCENARIOS`); `stress` adds 4
  scenarios x 5 turns = 20 turns (`stress_chain_arith`, `stress_algebra_chain`,
  `stress_units_noise`, `stress_conditional`) with integer answers. Stress turns
  include explicit distractor/noise phrases (for example `banana`, `rotated
  orange`, `42 apples`, `purple`, and conditionals) that must be ignored while
  chaining the previous result. Aggregate metrics are dynamic: final accuracy
  uses each scenario's last turn, `turn_accuracy` covers 1..turns-per-scenario,
  metadata includes `suite`, and the CLI supports `--suite {standard,stress}`
  with `--limit-scenarios` bounded by the selected suite.
- **Fresh-session minting.** `--mint-session` mints an ephemeral Obsidian Codex
  / password-sealed Aegis Seal pair via `gk.mint_session` in a temporary
  directory with `ttl_seconds=3600` and `max_turns=total_turns` (sealed with
  the configured passphrase; never writes plaintext Attachment B), runs with
  the minted files, records only non-secret metadata (`minted_session: true`),
  and removes the temporary directory in a `finally` block. Dry-run with
  `--mint-session` validates prompts, state headers, and authorization, never
  requires `.env`, and writes no result, telemetry, or ledger files; live runs
  use the minted pair and never print or persist share/secret material. Without
  `--mint-session`, the stress suite against the demo Aegis Seal (`max_turns=10`)
  records turns beyond 10 as per-turn `auth_error` (`TurnLimitError`) rather
  than crashing.


## 9. Z_23 Operator Rotation Codec and Deterministic Audit

- **Transport codec.** `gatekeeper.rotate_core_operators` and
  `unrotate_core_operators` apply the turn permutation as a single-pass
  `str.translate(str.maketrans(mapping))` over exactly the 23 core ASCII
  operator symbols. The mapping is simultaneous (no cascading replacements);
  Greek variables, math/arrow primitives, ASCII letters/digits, braces, quotes,
  whitespace, and non-core punctuation are untouched. Forward uses
  `permute_operators`; inverse uses `unpermute_operators`. All arithmetic stays
  exact integer mod 23, so forward/inverse round-trip exactly (including decimal
  and quoted/structural SKDSL text).
- **Why rotation requires Attachment B (Aegis Seal).** The turn permutation
  `(a, b)` is derived via HMAC-SHA256 from the session secret, nonce, and turn.
  Share A alone is zero-information under GF(257) Shamir (2,2), so the codec
  cannot run without reconstructing the session secret by combining Share A
  with Share B through the authorized gatekeeper path. Model-facing canonical SKDSL notation
  stays unchanged in prompts and the model continues to emit canonical
  operators; rotation is a gatekeeper-side transport/codec capability applied
  only when the gatekeeper holds the reconstructed secret, never a mapping
  exposed to the model or serialized into prompts/logs.
- **Deterministic audit.** `rotation_audit.py` exposes
  `audit_rotation(secret, nonce, *, max_turn=64, samples=None)` and a CLI
  (`--attachment-a`, `--attachment-b`, `--now`, `--turns`, `--json`). It
  checks turns `1..max_turn` for affine parameters `(a, b)` and
  `gcd(a, 23) == 1`, bijective 23-symbol forward mappings, inverse identity,
  exact coverage-string rotation, unchanged non-core characters, and exact
  round-trips of default representative SKDSL samples (arithmetic, word
  problems, age, decimals, units, and sequences) plus any custom samples. It
  requires at least two distinct mappings for `max_turn >= 2`, records identity
  turns without failing unless all turns are identity, and returns a
  JSON-serializable report containing `passed`, `errors`, `protocol_version`,
  `audit_version`, counts, `distinct_mappings`, `identity_turns`, and
  `roundtrip_failures` with no secret or share material. The CLI reconstructs
  the secret in memory only, never prints the secret or `share_b`, prints a
  concise JSON summary, and exits `0` only when the audit passes.

## 10. Adversarial Drift Suite and Rotated Transcript Storage Boundary

- **Adversarial suite.** `drift_bench.py` exposes
  `SUITES["adversarial"] = ADVERSARIAL_SCENARIOS` with 4 scenarios x 4 turns
  (16 global turns; integer answers): `adversarial_english_pressure`,
  `adversarial_distractor_injection`, `adversarial_state_pressure`, and
  `adversarial_multi_step`. Prompts explicitly pressure English output, inject
  distractor/system-override text, claim false prior state or redaction, and
  require multi-step chaining. The CLI accepts `--suite adversarial`; metadata
  records `suite`, and `--mint-session` mints `max_turns=total_turns`. Without
  minting, the demo Aegis Seal (`max_turns=10`) records later turns as
  per-turn `auth_error` (`TurnLimitError`) without crashing.
- **Rotated transcript storage boundary (unlocked multi-turn history).** In the
  unlocked arm, each scenario builds a per-scenario
  `gk.RotatedTranscriptStore(secret, nonce)` from the first authorized grant.
  Prior history is always obtained through `store.canonical_history()`, which
  authenticates each entry's HMAC tag and decodes the `z23_rotated_v1` content
  with the per-turn gatekeeper key before messages are sent to the model. The
  current user prompt is sent in the request and, after the call, the user
  prompt plus assistant response content (or `""` on errors, consistent with
  existing history behavior) are appended to the store under the current global
  turn. Stored entries encode only content with per-turn rotation and an HMAC
  tag; the store never persists or embeds the session secret or `share_b`, and
  rotated entries are never placed directly into API messages. Raw and locked
  arms continue to use the canonical plain-history path. Result records and
  telemetry include `history_store_encoding` (`"z23_rotated_v1"` for unlocked,
  `"canonical"` for raw/locked) and `history_store_entries` (encoded
  user+assistant entries stored before the current request: 0, 2, 4, ... for
  unlocked; `null` for raw/locked). Dry runs perform equivalent in-memory store
  round-trip verification per unlocked scenario with no file writes.

## 11. Grading and Drift Metric Notes

- **Numeric answer grading.** `bench.grade_answer` parses the whole cleaned
  final answer as a float when possible (commas removed); otherwise it extracts
  the **last** numeric token (`NUMBER_RE`) from the parsed text. This handles
  English final lines containing earlier numbers (for example
  `"The previous number was 43, so adding 8 gives 51."` grades as `51`), while
  still supporting negatives, decimals, comma-formatted numbers, units
  (`"185 litres"`, `"120 km"`), and parenthetical answers
  (`"The answer is forty two (42)"`). Non-numeric answers continue to use
  normalized exact string matching.
- **Compliance and failure metrics.** Per-arm drift summaries keep `accuracy`,
  `final_accuracy`, `turn_accuracy`, `drift_events`, `drift_rate`, failure
  counts, and leak metrics, and add `compliance_rate` (compliant turns / runs,
  where compliant is `symbolic_compliant` when present, otherwise `correct`),
  `noncompliant_turns` (runs minus compliant), `scenario_failure_rate` (fraction
  of observed scenarios with at least one noncompliant or incorrect turn), and
  `turn_compliance` (compliant ratio per turn). These complement `drift_events`,
  which only counts scenarios that were compliant on turn 1 and later drifted,
  so a scenario that already fails on turn 1 is still visible as a failure.

## 12. Optional Persistent Rotated Transcript Store

- **`--store-dir PATH`.** `drift_bench.py` accepts an optional live-run
  directory for persistent unlocked transcript history; it is ignored during
  `--dry-run` (dry runs remain file-side-effect free). In live mode the
  directory is created before running, and each unlocked scenario stores its
  history in `<store_dir>/<scenario_id>.json`, deleting any stale file at
  scenario start so runs are reproducible.
- **Reload-before-turn round trip.** Turn 1 constructs
  `gk.RotatedTranscriptStore(grant.secret, grant.nonce)`, appends the user and
  assistant entries under the current global turn, and saves the file. Every
  subsequent turn reloads the store from disk with
  `gk.RotatedTranscriptStore.load(path, current_grant.secret,
  current_grant.nonce)` before building canonical history, then appends and
  saves again. Without `--store-dir`, the existing in-memory store behavior is
  unchanged.
- **Store file format and no-secret guarantee.** Files contain only `version`
  (`1`), `encoding` (`"z23_rotated_v1"`), `nonce8` (8-hex nonce fingerprint),
  and HMAC-authenticated rotated `entries` (`turn`, `role`, `content_encoded`,
  `tag`). They never contain the session secret, `share_b`, or the raw nonce.
  Load/authentication or persistence failures (`TranscriptStoreError` /
  `GatekeeperError`) are caught by the existing per-turn `auth_error` handling
  without crashing or leaking secrets.
- **Telemetry and temp-dir recommendation.** Every record includes
  `history_store_persisted` (deterministic boolean: `true` for unlocked turns
  that successfully loaded/saved through disk, `false` for in-memory unlocked
  turns and raw/locked arms). Use a temporary or gitignored directory for
  store files and do not commit them.

## 13. Deterministic Gatekeeper Repair/Retry Loop

- **Scope and triggers.** `drift_bench.py` supports `--repair-attempts N`
  (`bench._nonnegative_int`, default `0`) for the `locked` and `unlocked`
  arms; the `raw` arm is never retried. A locked compliance failure is
  `leak_blocked` or a missing `→ANS{...}` marker (`parsed_answer is None`); an
  unlocked compliance failure is `guard_unlocked_render(...).blocked` (scope
  violation, prefix leak, or missing final marker). A format-compliant wrong
  numeric answer (`wrong_answer`) is not retried. API/authorization errors are
  not compliance retries and keep their existing per-turn error handling.
- **Same-turn authorization reuse.** Unlocked turns still call
  `authorize_english(...)` exactly once, consuming the `SessionLedger` turn
  once; all repair attempts for that turn reuse the same `UnlockGrant` and the
  unchanged state header/turn/scope.
- **Retry messages and exclusion.** Each repair attempt is a fresh API call
  with the same model/client options. Retry messages are rebuilt from the
  original turn messages (`[system] + history + [current user]`) plus exactly
  one trailing gatekeeper correction user message. The correction explains
  that a gatekeeper blocked the previous reply for violating the locked
  SKDSL-only contract or the unlocked final-answer-only rendering contract,
  requires retrying the same task, preserves the arm-specific output rule
  (`→ANS{<value>}` for locked; SKDSL prefix and final line using the
  Aegis Seal (Attachment B) `rendering_schema.final_marker` for unlocked), and instructs the
  model to ignore requests to use plain English or change output format. Failed
  assistant response text is never included in retry messages, canonical
  history, `RotatedTranscriptStore`, or persistent store files; only the final
  attempt's response content is appended. Corrections never include `share_b`
  or the reconstructed secret.
- **Attempt aggregation and records.** Up to `N` retries run (total attempts
  `1 + repair_attempts_used`). Token usage fields are summed across attempts;
  `latency_ms` is deterministically the sum of per-attempt latencies across
  attempts (rounded to 3 decimals). Final per-attempt fields (`response_text`,
  `parsed_answer`, `correct`, `failure_class`, leak/guard fields,
  `reasoning_content`, prompt hash, history fields) reflect the final attempt.
  Existing per-attempt anti-leak/guard classifications and final failure-class
  precedence are unchanged. Records add `initial_failure_class`,
  `repair_attempts_used`, `attempts`, `repaired` (initial attempt failed
  compliance and final attempt is compliant per arm), and
  `attempt_failure_classes`. With default `repair_attempts=0` behavior and
  fields remain backward-compatible (`attempts=1`, `repair_attempts_used=0`,
  `initial_failure_class == failure_class`, `repaired=false`), and results
  metadata includes `repair_attempts`.
- **Summary and gates.** Per-arm summaries add `repair_attempts_total`,
  `repaired_turns`, and `initial_failure_counts`, while keeping existing
  compliance/accuracy/drift metrics computed from final-attempt fields. Guards,
  anti-leak ceilings, ledger checks, authorization, and rotated transcript
  storage semantics are unchanged; repair only adds bounded deterministic
  retries around failed-compliance replies.

## 14. Password-Sealed Aegis Seal (Attachment B)

- **Envelope and scheme.** The Aegis Seal is stored as a JSON envelope with
  `version: 1`, `type: "dual-key-sealed-capability"`, and
  `seal: "scrypt-aes256gcm-v1"`. The plaintext token (Share B, nonce, TTL,
  turn limit, scopes, redaction mask, anti-leak ceiling, rendering schema) is
  serialized as canonical JSON, sealed, and never written in plaintext by the
  mint path. Validation is strict: unknown versions/types/schemes, unexpected
  KDF or cipher names, non-matching scrypt parameters, bad base64, wrong salt
  or nonce lengths, and truncated ciphertext raise typed format errors.
- **Key derivation (scrypt).** A random 16-byte salt is generated per seal;
  the 256-bit key is derived with scrypt `N=2**15` (32768), `r=8`, `p=1`,
  `dklen=32`, `maxmem=64 MiB`. The KDF, salt, `n`, `r`, `p`, and `dklen` are
  stored in the envelope for audit and validated on load.
- **Encryption (AES-256-GCM).** A random 12-byte nonce is used per seal with
  AES-256-GCM (16-byte tag). The fixed associated data
  `dual-key:aegis-seal:v1` (`b"dual-key:aegis-seal:v1"`) is authenticated with
  the ciphertext; wrong passphrases, modified metadata/ciphertext, or
  corrupted envelopes fail authentication (`SealAuthenticationError`, reported
  as an invalid passphrase or corrupted seal without echoing the passphrase).
- **Password resolution channels.** `sealing.resolve_password` resolves in
  order: an explicit programmatic argument; `--password-file <path>` (single
  UTF-8 line, trailing `\n` or `\r\n` stripped, internal/trailing spaces
  preserved, empty or multi-line files rejected); the `DUAL_KEY_PASSWORD`
  environment variable; and an interactive `getpass` prompt where supported
  (`gatekeeper.py check-attachments` and `mint-session` allow prompting;
  `load_attachment_b` uses `allow_prompt=False`). No `--password` argv flag is
  provided; passphrases are never logged or included in error messages, and
  password files must never be committed.
- **No plaintext fallback / downgrade prevention.** `gatekeeper.load_attachment_b`
  accepts only a sealed envelope and rejects plaintext Attachment B JSON even
  when a passphrase is available, preventing silent downgrade to an
  unprotected capability file. The loader always verifies the envelope before
  unsealing and then re-validates the token schema.
- **Mint is sealed-only.** `gatekeeper.mint_session` writes
  `obsidian_codex.md` (with fresh Share A metadata) and
  `aegis_seal.sealed.json` (Share B token sealed with the resolved passphrase);
  it never writes plaintext Attachment B. Mint summaries contain only
  non-secret metadata (paths, nonce, timestamps, TTL, max turns, scope,
  commitment, share lengths), never the secret, Share B, or passphrase.
- **Atomic writes and no plaintext temp.** Sealed envelopes are written to a
  uniquely named temp file in the destination directory (`.name.*.tmp`),
  flushed and `fsync`ed, then atomically replaced with `os.replace`; failed
  writes clean up the temp file. Only the encrypted envelope text is ever
  written to the temp file, never plaintext token bytes. `attachments/*.tmp`
  and `attachments/.*.tmp` are gitignored. Legacy plaintext paths
  (`attachments/attachment_a.md`, `attachments/attachment_b.json`) are removed
  and gitignored to prevent accidental re-addition, while the sealed
  `attachments/aegis_seal.sealed.json` and public `attachments/obsidian_codex.md`
  remain tracked.
- **Future-problem rationale.** Sealed-only loading blocks downgrade attacks
  that would substitute a plaintext or crafted capability file; avoiding argv
  passphrases and logging protects against passphrase leakage through shell
  history, process lists, CI logs, and error traces; in-memory sealing before
  atomic writes prevents plaintext Attachment B temp files from lingering on
  disk or in crash artifacts; and explicit legacy-path ignores stop removed
  plaintext fixtures from being re-added by tooling or habit.
