# Onyx v1.0 I.R.I.S. Video Studio Pro Render Report

- **Date:** 2026-12-28 (local)
- **Onyx workspace:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
- **Renderer workspace:** `C:\Users\Sipho\Documents\Projects\LocalCompanion` (files not modified except generated outputs in `data\videos`)
- **Python:** `py` (Python 3.15.2), `iris_video_pro_render.py` / `iris_video_pro.py`, Playwright Chromium, imageio-ffmpeg
- **Voice:** `en-ZA-LukeNeural` (primary voice succeeded on every scene; no fallback voice or silent fallback used)
- **Scope:** Added only the two storyboards, the stable-name rendered artifacts, and this report under `demo\`. Existing README/docs/old demo files were not modified. No commit made. `.env` and API keys were never read or printed.

## 1. Deliverables (stable names in `demo\`)

| Deliverable | Bytes | SHA-256 |
|---|---:|---|
| `onyx_v1_demo_90s.json` (storyboard source) | 11,034 | `212bfce999f955769f0bfc7a7f21fe27bcfa5cc248f3f90ae79b2ea4edbceea3` |
| `onyx_v1_demo_1080p.mp4` | 8,397,689 | `8038aff8d1a129117682dfeabaad9e345c477437383077c71bdfb1f5a37badca` |
| `onyx_v1_demo_1080p.meta.json` | 863 | `8bd042c9eabde17b741837639d2a4d2409790845498b6c16fc9b10b30b3c495a` |
| `onyx_v1_demo_1080p.srt` | 1,539 | `664ccb0bf80dae390dd995f9ce276960ba3c1df578e2523cf14c80af1e9a762f` |
| `onyx_v1_demo_1080p.png` (poster) | 561,295 | `82a91b1df2b272b4616c1cb5eb98e74d48f198abb19a7ee1bc719ecd84112a0b` |
| `onyx_v1_teaser_45s.json` (storyboard source) | 5,870 | `c71638cb1018a1afb8ce7be1b161040f32d081cc16875736cea6cd71d68062bd` |
| `onyx_v1_teaser_1080x1920.mp4` | 3,937,025 | `2b436c69488835c4d8b41a61d8665b021f9103db8fac16c55c5109ea3bfd1ed7` |
| `onyx_v1_teaser_1080x1920.meta.json` | 950 | `789b7f5a0e80be0dc27a1dd9fe7078486585c136f22e25337be0c09f56e6a3bb` |
| `onyx_v1_teaser_1080x1920.srt` | 926 | `a92483795db77943372204760d501e04578de4601be4c3a7bfbc711496d4df38` |
| `onyx_v1_teaser_1080x1920.png` (poster) | 610,436 | `6a51ff716ee98c88c43d32d6a29470716c556b3eaade74449d98e9bfba04921f` |

All stable-name copies were verified byte-identical to their original generated files in `LocalCompanion\data\videos`. Original generated files remain untouched.

### Source-to-stable name map

| Original file in `LocalCompanion\data\videos` | Stable copy in `demo\` |
|---|---|
| `20261228-222100_onyx-v1-0-demo-90s.mp4` | `onyx_v1_demo_1080p.mp4` |
| `20261228-222100_onyx-v1-0-demo-90s.meta.json` | `onyx_v1_demo_1080p.meta.json` |
| `20261228-222100_onyx-v1-0-demo-90s.srt` | `onyx_v1_demo_1080p.srt` |
| `20261228-222100_onyx-v1-0-demo-90s.png` | `onyx_v1_demo_1080p.png` |
| `20261228-222704_onyx-v1-0-teaser-45s-vertical.mp4` | `onyx_v1_teaser_1080x1920.mp4` |
| `20261228-222704_onyx-v1-0-teaser-45s-vertical.meta.json` | `onyx_v1_teaser_1080x1920.meta.json` |
| `20261228-222704_onyx-v1-0-teaser-45s-vertical.srt` | `onyx_v1_teaser_1080x1920.srt` |
| `20261228-222704_onyx-v1-0-teaser-45s-vertical.png` | `onyx_v1_teaser_1080x1920.png` |

**Meta naming note:** the copied `.meta.json` files are byte-identical to the renderer originals, so their internal `filename`, `srt_filename`, `poster_filename`, and `file_path` fields still name the original LocalCompanion files. This mapping is the stable name map; `demo\README.md` was intentionally left unchanged per the "do not modify README/docs/old demo files yet" constraint. A future README follow-up can link this map.

## 2. Render commands

Run from `C:\Users\Sipho\Documents\Projects\LocalCompanion`:

```powershell
py iris_video_pro_render.py --storyboard C:\Users\Sipho\Documents\Projects\Dual-key-protocol\demo\onyx_v1_demo_90s.json --out-dir C:\Users\Sipho\Documents\Projects\LocalCompanion\data\videos --voice en-ZA-LukeNeural
py iris_video_pro_render.py --storyboard C:\Users\Sipho\Documents\Projects\Dual-key-protocol\demo\onyx_v1_teaser_45s.json --out-dir C:\Users\Sipho\Documents\Projects\LocalCompanion\data\videos --voice en-ZA-LukeNeural
```

- **Demo render time:** 363.9 s (~6m04s), 2,670 frames at 30 fps.
- **Teaser render time:** 182.5 s (~3m03s), 1,350 frames at 30 fps.
- **Total render time:** ~546.4 s (~9m06s).

## 3. Storyboards

### `onyx_v1_demo_90s.json` (1920x1080, 30 fps, 89.000 s, 8 scenes)

| # | Scene id | Layout | Time range | Dur | Key content |
|---:|---|---|---|---:|---|
| 1 | `title` | `title` | 00:00.000-00:06.000 | 6.0 | ONYX / "PGP & Programmable View Keys for AI Sessions"; local-first, model-agnostic, MCP-native |
| 2 | `hook` | `pain_gain` | 00:06.000-00:16.000 | 10.0 | "Your AI sees everything. Your client shouldn't."; raw transcript pain vs Aegis Seal v2 five sealed compartments |
| 3 | `architecture` | `architecture` | 00:16.000-00:27.000 | 11.0 | Argon2id (64 MiB, t=3, p=4, 16B salt), HKDF-SHA256 K_master -> K_session -> K_epoch(turn//10) -> K_comp, five compartments, AES-256-GCM canonical AAD, Obsidian Codex is NOT encryption |
| 4 | `terminal` | `terminal` | 00:27.000-00:42.000 | 15.0 | `onyx init` (local passphrase placeholder box + optional 2-of-3 SLIP-0039 recovery cards), `onyx doctor` 12 ok 0 fail, `onyx unlock --ttl 30m`, `onyx mcp-install --client kilo` |
| 5 | `mcp_flow` | `mcp_flow` | 00:42.000-00:59.000 | 17.0 | Verified tool cards: `codex_status` UNLOCKED; turn 1 sealed (`summary_public` + fake `raw_pii_vault` Client SSN 000-00-0000); Lens `30343f40122122f9a2ec5570caaae96f`; `summary_public` rendered; `raw_pii_vault` PolicyValidationError denied; revoke -> revoked -> SEAL_REVOKED; zero secret findings |
| 6 | `compartment_proof` | `compartment_proof` | 00:59.000-01:11.000 | 12.0 | Only `summary_public` allowed; `raw_pii_vault` locked/denied; metrics array + bullets: 1024 tests passed / 2 skipped; 60/60 DeepSeek + 60/60 Gemini lexicon (Claude probe deferred for v1.0); 490/490 live calls; parity 1.0; leak rate 0.0; unauthorized decrypts 0; guard 1214 0 failures; live MCP acceptance PASS |
| 7 | `threat_model` | `threat_model` | 01:11.000-01:21.000 | 10.0 | Crypto-enforced; Gatekeeper-enforced; Advisory (Mode-1 offline bundles advisory expiry; Codex compression not secrecy) |
| 8 | `cta` | `cta` | 01:21.000-01:29.000 | 8.0 | `pip install dual-key-protocol==1.0.0`; PyPI and GitHub URLs; MIT open source; "Own the vault. Share the view." |

Rich fields included per scene: `kicker`, `headline`, `body`, `terminal` / `diagram` / `metrics` as applicable, 2 `captions`, `narration`, `duration`, `transition`.

### `onyx_v1_teaser_45s.json` (1080x1920 vertical, 30 fps, 45.000 s, 6 scenes)

| # | Scene id | Layout | Time range | Dur | Key content |
|---:|---|---|---|---:|---|
| 1 | `hook` | `hook` | 00:00.000-00:06.600 | 6.6 | Your AI sees everything. Your client shouldn't. Share only your chosen view. |
| 2 | `architecture` | `architecture` | 00:06.600-00:14.800 | 8.2 | Argon2id, HKDF-SHA256 -> five sealed compartments, AES-256-GCM + canonical AAD; Codex is compression, not encryption |
| 3 | `lens_proof` | `mcp_flow` | 00:14.800-00:23.300 | 8.5 | Status UNLOCKED, turn 1 sealed, Lens mint (summary_public only, 60m, revocable), render_view proof, raw_pii_vault PolicyValidationError denied |
| 4 | `revoke` | `mcp_flow` | 00:23.300-00:28.800 | 5.5 | codex_revoke_seal -> revoked; post-revoke render -> SEAL_REVOKED |
| 5 | `metrics` | `metric_strip` | 00:28.800-00:36.800 | 8.0 | 1024 tests, 490/490 live calls, 60/60 lexicon (Claude deferred), parity 1.0, leak rate 0.0, guard 1214 0 failures |
| 6 | `cta` | `cta` | 00:36.800-00:45.000 | 8.2 | `pip install dual-key-protocol==1.0.0`, PyPI, GitHub, MIT open source, "Own the vault. Share the view." |

Narration text was trimmed and re-measured with the renderer's TTS module so every scene's audio fits inside its configured duration (`en-ZA-LukeNeural`; 0 TTS warnings). An initial demo draft with longer narration expanded to 112.21 s; it was superseded by this 89.0 s render and its files (`20261228-220812_onyx-v1-0-demo-90s.*`) remain untouched in `LocalCompanion\data\videos` and were not copied to `demo\`.

## 4. Output verification

| Check | `onyx_v1_demo_1080p.mp4` | `onyx_v1_teaser_1080x1920.mp4` |
|---|---|---|
| Exists / size | Yes / 8,397,689 bytes | Yes / 3,937,025 bytes |
| Container / video codec | MP4 / H.264 High, yuvj420p, progressive | MP4 / H.264 High, yuvj420p, progressive |
| Resolution / aspect | 1920x1080 (16:9) | 1080x1920 (9:16) |
| FPS | 30 fps | 30 fps |
| Duration (ffmpeg probe) | 00:01:29.00 (89.000 s) | 00:00:45.00 (45.000 s) |
| Meta duration / resolution / fps | 89.0 / 1920x1080 / 30 | 45.0 / 1080x1920 / 30 |
| Audio stream | AAC LC, 48000 Hz, stereo, ~123 kb/s | AAC LC, 48000 Hz, stereo, ~121 kb/s |
| Audio present / warnings | `has_audio=true`, `audio_warning=""`, `audio_warnings=[]` | `has_audio=true`, `audio_warning=""`, `audio_warnings=[]` |
| Audio level (volumedetect) | mean -27.1 dB, max -6.5 dB (not silent) | mean -27.4 dB, max -7.4 dB (not silent) |
| Voice | `en-ZA-LukeNeural` | `en-ZA-LukeNeural` |
| SRT | 8 blocks, monotonic, 00:00:00.000 -> 00:01:29.000 | 6 blocks, monotonic, 00:00:00.000 -> 00:00:45.000 |
| Poster | exists, PNG 1920x1080, 561,295 bytes | exists, PNG 1080x1920, 610,436 bytes |
| Copied meta | byte-identical to renderer meta | byte-identical to renderer meta |

SRT scene starts (demo): 0.000, 6.000, 16.000, 27.000, 42.000, 59.000, 71.000, 81.000 s. All block starts/ends are strictly increasing and non-overlapping.

## 5. Narration and audio status

- **Voice:** `en-ZA-LukeNeural` succeeded for all 8 demo scenes and all 6 teaser scenes.
- **Audio status:** real TTS narration in both MP4s; `audio_warnings` empty; no fallback voice (`en-US-AndrewNeural` / `en-GB-RyanNeural`) and no silent fallback needed.
- **Per-scene audio fit:** demo audio durations (s) 5.06, 8.42, 9.74, 14.47, 16.12, 9.79, 9.14, 7.51 vs scene durations 6, 10, 11, 15, 17, 12, 10, 8. Teaser audio durations (s) 6.19, 7.46, 7.53, 4.89, 7.20, 7.51 vs scene durations 6.6, 8.2, 8.5, 5.5, 8.0, 8.2.

## 6. Validation and secret scan

- **Storyboard validation:** both JSON files parse, pass renderer `normalize_storyboard` and `--html-only` compilation, and use only supported layouts.
- **Layout check:** per-scene screenshots were inspected before final render; no content overlapped captions or the stage edges.
- **Secret scan:** scanned both storyboards plus copied `.srt` and `.meta.json` files for `sk-/pk-/rk-/ak-` key tokens, `Bearer` tokens, secret/password/api-key/token assignments, SSN-like values, long base64 tokens, and `.env` references.
  - **Result:** 0 real secret findings. The only hits are the explicitly fake demo SSN `000-00-0000` in the two storyboards (allowed; labelled "fake" / "Client SSN: 000-00-0000").
  - The terminal scene contains only a placeholder line: `<generated passphrase shown once, never logged or recorded>`; no real passphrase, recovery mnemonic, token value, or key appears in any artifact.
  - Copied `.srt` and `.meta.json` files: clean (0 findings).
  - `.env` was never read or printed; no API keys were used for these renders.