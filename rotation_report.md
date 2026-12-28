# Z_23 Operator Rotation Codec Verification Report

- **Run date (UTC):** 2026-12-27 (workspace local date 2026-12-28).
- **Scope:** Independent deterministic verification of the Z_23 operator-rotation codec and `rotation_audit.py` in `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`.
- **API key / live calls:** `.env` and API keys were never read or printed. No live API calls were made.
- **Workspace changes:** Only this report (`rotation_report.md`) was added. No source files, tests, attachments, or docs were modified.
- **Scratch hygiene:** The minted session and scan scripts were created in a system-temp directory outside the workspace and removed after evidence capture. No scratch files remain.
- **Leakage:** No secret, API key, or Share B values appear in this report or in any captured audit output.

## 1. Deterministic gate results

| Command | Result |
|---|---|
| `py -m pytest -q` | PASS — `151 passed in 1.63s` |
| `py lexicon_audit.py` | PASS — 60 symbols: 23 ASCII 1-byte, 21 Greek 2-byte, 16 math 3-byte |
| `py bench.py --dry-run` | OK — 10 tasks, arms raw/locked/unlocked, 30 prompt builds |
| `py drift_bench.py --dry-run` | OK — 3 scenarios, 3 turns/scenario, 9 global turns, 27 prompt builds |
| `py drift_bench.py --suite stress --limit-scenarios 1 --mint-session --dry-run` | OK — 1 scenario, 5 turns, 5 global turns, 15 prompt builds |

All commands exited 0. The stress dry run minted a temporary session for prompt construction only and wrote no result, telemetry, or ledger files.

## 2. Committed demo attachment audit

Command:

```text
py rotation_audit.py --attachment-a attachments/attachment_a.md --attachment-b attachments/attachment_b.json --now 2026-12-27T21:30:00Z
```

Exit code: `0`. Stderr: empty. Stdout summary:

```json
{
  "status": "OK",
  "passed": true,
  "errors": [],
  "protocol_version": "0.1",
  "audit_version": "1",
  "nonce": "demo-session-2026-12-27",
  "max_turn": 10,
  "turns_checked": 10,
  "operators_checked": 230,
  "samples_checked": 50,
  "distinct_mappings": 10,
  "identity_turns": [],
  "roundtrip_failures": 0
}
```

Verified required metrics: `passed=true`, `turns_checked=10`, `operators_checked=230`, `samples_checked=50`, `distinct_mappings=10` (>1), `roundtrip_failures=0`, and `errors=[]`.

Output leak scan (reconstructed demo secret in memory only): the secret hex (lower/upper), base64 secret, Share B JSON key, and serialized Share B array were all absent from stdout and stderr.

## 3. Freshly minted temp-session audit

Mint command:

```text
py gatekeeper.py mint-session --out-dir <TEMP>/session --ttl-seconds 600 --max-turns 25
```

Mint result: exit code `0`, `status="OK"`, `ttl_seconds=600`, `max_turns=25`, `scope="final_answer_only"`, share lengths `a=32` and `b=32`, issued `2026-12-27T22:14:08.122699Z`, expires `2026-12-27T22:24:08.122699Z`. The session files were written to a temp directory outside the workspace; the mint output contained only non-secret metadata (the fresh nonce and commitment are not reproduced in this report).

Audit command (no `--now` passed, so current time is used, within the 600-second TTL):

```text
py rotation_audit.py --attachment-a <TEMP>/session/attachment_a.md --attachment-b <TEMP>/session/attachment_b.json --turns 25
```

Exit code: `0`. Stderr: empty. Stdout summary (fresh nonce omitted from this report):

```json
{
  "status": "OK",
  "passed": true,
  "errors": [],
  "protocol_version": "0.1",
  "audit_version": "1",
  "max_turn": 25,
  "turns_checked": 25,
  "operators_checked": 575,
  "samples_checked": 125,
  "distinct_mappings": 25,
  "identity_turns": [],
  "roundtrip_failures": 0
}
```

Verified required metrics: `passed=true`, `turns_checked=25`, `operators_checked=575`, `samples_checked=125`, `distinct_mappings=25` (>1), `roundtrip_failures=0`, and `errors=[]`.

Output leak scan (reconstructed minted secret in memory only): the secret hex (lower/upper), base64 secret, Share B JSON key, and serialized Share B array were all absent from stdout and stderr. The minted session directory and scratch scripts were then deleted.

## 4. Inline codec round-trip check

A tiny offline Python check used a synthetic secret (not the demo or minted session secret), nonce `inline-z23-check`, turn `1`, and the canonical sample `α:17; β:23; α*β→δ; ε→ANS{410}`:

- `rotate_core_operators` produced a different string than the input (`rotated_differs=True`).
- `unrotate_core_operators` restored the original sample exactly (`roundtrip_exact=True`).
- A non-core probe (`αβγδεζηθ→←↔∀∃∈ABCxyz0123456789{}[]"'\t\n\r \\`) was byte-identical after both rotate and unrotate (`non_core_probe_unchanged=True`).
- Non-core categories in the rotated sample were preserved (`non_core_categories_preserved=True`): Greek variables, arrow/relation primitives, ASCII letters/digits, `ANS`, and braces remained untouched.

The check printed no secret material.

## 5. Codec interpretation

- **Single-pass over 23 core ASCII operators.** `rotate_core_operators` and `unrotate_core_operators` apply a simultaneous `str.translate(str.maketrans(mapping))` over exactly the 23 symbols in `CORE_OPERATORS` (the Tier-1 ASCII punctuation operators). Simultaneous translation means no cascading replacements.
- **Exact affine permutation over Z_23.** For a given secret, nonce, and turn, `derive_turn_permutation` derives `(a, b)` via HMAC-SHA256 over `{nonce}:{turn}`: `a` in `1..22` with `gcd(a, 23) = 1`, and `b` in `0..22`. The mapping is `index -> (a*index + b) mod 23`; forward uses `permute_operators`, inverse uses `unpermute_operators`. All arithmetic is exact integer mod 23, so forward/inverse round-trip exactly.
- **Non-core characters unchanged.** Greek variables, math/arrow/relational primitives, ASCII letters/digits, braces, quotes, whitespace, and punctuation outside the 23-symbol table are not in the translation table and remain unchanged.
- **B-derived secret required.** The turn permutation key is derived from the session secret. That secret is reconstructed only through the authorized gatekeeper path: GF(257) Shamir (2,2) reconstruction from Share A in Attachment A plus Share B in Attachment B, after nonce, TTL, turn-limit, scope, and commitment checks. Share A alone is zero-information, so the codec cannot operate without the Share-B-derived capability. The audit reconstructs the secret in memory only and prints no secret or Share B material.
- **Gatekeeper transport capability, not a prompt-level cipher.** Model-facing canonical SKDSL notation is unchanged in prompts, and the model continues to emit canonical operators. The rotation is a gatekeeper-side transport/codec capability applied only when the gatekeeper holds the reconstructed secret; the mapping is never exposed to the model or serialized into prompts/logs.

## 6. Caveats

- **Demo fixtures are not production security.** The committed Attachment A/B pair uses known demo shares, a fixed demo nonce, and a long TTL for offline tests, dry runs, and reproducible checks only.
- **Mechanics vs. semantics.** The audit validates affine parameter validity, 23-symbol bijectivity, inverse identity, exact coverage-string rotation, non-core invariance, and exact round-trips on representative SKDSL samples. It does not validate semantic equivalence of rotated operator meanings in live model output. No live model calls were made here; prior stress work (`drift_report_stress.md`) also notes that existing grading does not verify rotated-operator semantics.
- **Character-level scope.** Because rotation is `str.translate` over the 23 core ASCII symbols, every occurrence of those symbols is rotated wherever it appears, including punctuation inside structural or quoted text (for example `:`, `;`, `.`, `,`, `(`, `)`, `_`, `#`). This is not token-aware, but it remains an exact bijection and round-trips on decimal and quoted/structural samples.
- **Audit path and ledger.** The audit CLI authorizes turn 1 and then deterministically evaluates mappings for turns `1..max_turn`; it does not use a persistent ledger. Identity turns are allowed by design as long as not all audited turns are identity; neither audited session had identity turns.
- **Leak-scan scope.** The programmatic scan checked for the reconstructed secret in hex (lower/upper) and base64, plus the Share B JSON key and serialized Share B array, in CLI stdout/stderr. It is a targeted leak scan, not a general DLP/entropy scan; non-secret metadata such as the demo nonce and the secret commitment hash are permitted in CLI output.
- **Single deterministic run.** Results are deterministic offline checks; the minted session was ephemeral (TTL 600s, max_turns 25) and was removed after capture.

## 7. Next actions

1. **Apply rotation in a transport/storage path where the gatekeeper holds the reconstructed secret** (for example, wrapping/unwrapping serialized SKDSL payloads or stored turn records per turn), then verify end-to-end round-trip and confirm the secret/mapping never enters prompts, telemetry, or logs.
2. **Or add deeper semantic checks if desired:** canonical SKDSL graph equivalence before/after rotation, or model-output semantic validation against the rotated mapping, while keeping `rotation_audit.py` as the deterministic codec gate.
3. **Keep hygiene:** use the demo attachments for offline reproducibility only, mint fresh sessions outside the workspace for any live or extended tests, and continue scanning outputs for secret/Share B leakage.

This report contains no secret, API key, or Share B values, and all temporary scratch material has been removed.
