# Onyx v1.0 Lexicon Audit Resolution Report

- **Date (UTC):** 2026-12-28
- **Scope:** Replace the 16 DeepSeek-disqualified Obsidian Codex glyphs, then
  resolve the 7 Gemini 3.8 Flash failures in the v1.0 math tier, and leave all
  v0.1 assets/modules unchanged.

## Original 16 DeepSeek failures

- **10 core glyphs failed contextual `x{g}y` atomicity (2 tokens instead of 3):**
  `+ - * / = . , ( ) _`
- **6 math glyphs failed isolated (2 tokens instead of 1) and contextual (4 instead of 3):**
  `∃ ∉ ⊂ ⊃ ∨ ↔`

## Replacement search and chosen v1 lexicon

- **ASCII punctuation pool:** all printable ASCII punctuation was tested. Five previously unused candidates passed both exact DeepSeek checks: `"`, `$`, `\`, `]`, `` ` ``. (`'`, `[`, `{`, `}` and the failed old core glyphs did not pass.)
- **Two-byte BMP pool for the remaining 5 core slots:** `± × ÷ « »` all pass isolated=1 and contextual=3.
- **Core replacement set (10):** `± × ÷ " $ \ ] « »` plus the backtick glyph (`` ` ``), replacing `+ - * / = . , ( ) _`.
- **Math/arrow/set/logic pool:** all U+2190-U+22FF glyphs were tested (42 of 368 passed exact atomicity). Six new passing glyphs were chosen: `∩ ∪ ⊕ ∼ ∴ ⊥` replacing `∃ ∉ ⊂ ⊃ ∨ ↔`.
- **Preservation:** all 44 previously passing v0.1 glyphs were initially retained in v1 (13 ASCII + 21 Greek + 10 math); after the Gemini replacement below, 42 of those remain (the old `∧` and `≡` were also removed).
- **Final counts:** 60 unique BMP glyphs, no zero-width characters.
  - Core operators: **23** in canonical order (`18` 1-byte ASCII + `5` 2-byte BMP: `± × ÷ « »`).
  - Tier byte counts: `ascii=18` (1-byte), `greek=26` (2-byte: 5 core 2-byte operators + 21 Greek variables), `math=16` (3-byte). The v1 `greek` tier is explicitly the 2-byte BMP tier bucket; this adaptation is documented in `onyx/codex/lexicon_v1.py`.

## Gemini 3.8 Flash probe and 7 replacements

- **Failures reported by the user's Gemini 3.8 Flash 10x delta probe (53/60 atomic):**
  `∧ ≡ ∩ ∪ ⊕ ∴ ⊥` (2.0 tokens each; all six initial replacement targets were affected, with `∼` surviving).
- **Candidate search:** all remaining U+2190-U+22FF BMP glyphs were filtered
  through the DeepSeek exact check (isolated 1 token, contextual `x{g}y` 3
  tokens), yielding 26 candidates. Those 26 were probed raw-HTTP against
  `gemini-3.8-flash` using the 10x delta method (`base = count("A B")`,
  `probe = count("A" + (" " + g) * 10 + " B")`, accept `delta/10 <= 1.1`).
  Fourteen passed both DeepSeek exact and Gemini delta <= 1.1:
  `↑ ↓ ∂ ∆ ∑ − ∗ √ ∞ ∠ ∣ ∫ ≈ ⋅`.
- **Chosen 7 unique 3-byte BMP replacements (tier `math`):**

  | Removed v1 glyph | New glyph | Code point | Name | Role |
  | --- | --- | --- | --- | --- |
  | `∧` | `⋅` | U+22C5 | dot-operator | logical and/conjunction |
  | `≡` | `≈` | U+2248 | approx | equivalence/approximation |
  | `∩` | `∣` | U+2223 | divides | relation/restriction |
  | `∪` | `∑` | U+2211 | sum | aggregation/union |
  | `⊕` | `∆` | U+2206 | increment | difference/alternative |
  | `∴` | `√` | U+221A | radical | derived result/conclusion |
  | `⊥` | `↓` | U+2193 | darrow | decrease/contradiction/bottom |

- **Replacement maps:**
  - `V1_GEMINI_REPLACEMENTS` maps the 7 failed v1 glyphs to the 7 new glyphs
    above.
  - `V1_OLD_TO_NEW_REPLACEMENTS` keeps its 16 entries with affected targets
    updated: `∃→√`, `∉→∣`, `⊂→∑`, `⊃→↓`, `∨→∆`, `↔→∼`.
- **Final Tier 3 set (16 symbols):** `∀ ∈ ⋅ ≈ ≠ ≤ ≥ → ← ⇒ ∣ ∑ ∆ ∼ √ ↓`.

## DeepSeek-V4.1-Flash-1214 exact audit result

- Tokenizer downloaded outside the workspace from Hugging Face (`tokenizer.json`, HTTP 200, 6,367,257 bytes) and loaded with `tokenizers==0.23.3` `Tokenizer.from_file`; temporary directory deleted after the audit.
- **Result: 60/60 passed.**
  - Isolated glyph checks: **60/60** (`len(encode(g, add_special_tokens=False).ids) == 1`).
  - Contextual `x{g}y` checks: **60/60** (`len(encode("x"+g+"y", add_special_tokens=False).ids) == 3`).
  - Failures: `[]`; disqualified count: `0`.

## Gemini 3.8 Flash live probe result

- **Method:** raw HTTP `POST https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:countTokens`
  via `urllib`, key supplied only in memory from the local `.env`
  (`GEMINI_API_KEY`); never printed, logged, or written.
- **Result: 60/60 passed.**
  - Base count `A B` = 2; every glyph probe delta = 1.0 tokens/glyph (max 1.0 <= 1.1); failures `[]`.
  - Orchestrator with DeepSeek tokenizer + Gemini raw-HTTP counter:
    `passed=true`, `plane0_precheck.passed=true`, `disqualified_count=0`,
    `deepseek.passed=true`, `gemini.passed=true`.

## Anthropic probe result

- **Not run (unavailable):** `ANTHROPIC_API_KEY` is absent from `os.environ`
  and from the permitted local `.env` key check. No Anthropic request was
  made. Status remains `pending Anthropic key`; orchestrator `complete=false`.

## Files created / updated

- `onyx/codex/lexicon_v1.py` (updated): 7 Gemini-failing math glyphs replaced,
  `V1_GEMINI_REPLACEMENTS` added, old-to-new map targets updated; 60 symbols,
  23 core operators and tier counts unchanged.
- `attachments/obsidian_codex_v1.md` (updated): Tier 3 glyphs, usage notes,
  DSL examples, and audit status note updated; metadata `core_operators`
  unchanged.
- `tests/test_lexicon_v1.py` (updated): asserts 60 unique glyphs, 7
  replacements present/unique, old failed glyphs absent, updated old-map
  targets, and codex audit status.
- `lexicon_v1_report.md` (this report).
- `onyx/codex/lexicon_audit.py` and `tests/test_cross_tokenizer_audit.py`
  needed no code changes (defaults resolve dynamically from `lexicon_v1`).

## Test result

- `py -m pytest -q`: **1017 passed, 2 skipped** (the two pre-existing
  Windows-specific POSIX mode-bit skips). All prior v0.1 tests remain green;
  v0.1 `lexicon_audit.py` and `attachments/obsidian_codex.md` were not modified.

## Blockers / remaining pending probes

- **Anthropic `messages.count_tokens` live probe (`claude-opus-5-6`) is
  pending an Anthropic key.** DeepSeek and Gemini 3.8 Flash both pass 60/60;
  full cross-tokenizer `complete=true` and hard freeze remain pending the
  Anthropic probe.
- No API keys/secrets are included in this report or any modified file.

---

## Final v1.0 Release Status (2026-12-28)

This final status supersedes the earlier "Anthropic probe result" and "Blockers / remaining pending probes" wording for v1.0 release purposes; prior audit history above is preserved.

### Final replacement set (7 glyphs)

| Removed v1 glyph | New glyph | Code point | Name |
| --- | --- | --- | --- |
| `∧` | `⋅` | U+22C5 | dot-operator |
| `≡` | `≈` | U+2248 | approx |
| `∩` | `∣` | U+2223 | divides |
| `∪` | `∑` | U+2211 | sum |
| `⊕` | `∆` | U+2206 | increment |
| `∴` | `√` | U+221A | radical |
| `⊥` | `↓` | U+2193 | darrow |

Shorthand: `∧→⋅ ≡→≈ ∩→∣ ∪→∑ ⊕→∆ ∴→√ ⊥→↓`.

### Final results

| Probe | Result | Status |
| --- | --- | --- |
| DeepSeek-V4.1-Flash-1214 local exact audit | **60/60** isolated (1 token) + **60/60** contextual `x{g}y` (3 tokens) | PASS |
| Gemini 3.8 Flash `countTokens` 10x delta | **60/60** pass; all deltas 1.0 <= 1.1 | PASS |
| Claude / Anthropic `messages.count_tokens` | Not run (no Anthropic key/model) | **Deferred for v1.0**; future probe pending |

- Final v1.0 lexicon: 60 unique BMP glyphs, 23 core operators, Tier 3 set `∀ ∈ ⋅ ≈ ≠ ≤ ≥ → ← ⇒ ∣ ∑ ∆ ∼ √ ↓`; 42 of the 44 originally passing v0.1 glyphs are retained (old `∧` and `≡` were replaced).
- The Claude probe is honestly deferred for v1.0 and does not block the v1.0 release; any future cross-tokenizer `complete=true` / hard freeze requires that third probe.
- No API keys or secrets are included in this report or any modified file.