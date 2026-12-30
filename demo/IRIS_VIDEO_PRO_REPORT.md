# Onyx v1.0 I.R.I.S. Video Studio Pro Render Report

- **Date:** 2026-12-28 (local)
- **Onyx workspace:** `C:\Users\Sipho\Documents\Projects\Dual-key-protocol`
- **Renderer workspace:** `C:\Users\Sipho\Documents\Projects\LocalCompanion` (files not modified except generated outputs in `data\videos`)
- **Python:** `py` (Python 3.15.2), `iris_video_pro_render.py` / `iris_video_pro.py`, Playwright Chromium, imageio-ffmpeg
- **Voice:** `en-ZA-LukeNeural` (primary voice succeeded on every scene; no fallback voice or silent fallback used)
- **Scope:** Final single 720p flagship deliverable re-rendered with the updated static-typography renderer at `--output-resolution 1280x720`; obsolete 1080p and vertical teaser artifacts remain removed from `demo/`. Updated only `demo/`, root `README.md` Demo Videos, and `docs/DEMO_SCRIPT.md`. No source/tests/LocalCompanion files were modified. `.env` and API keys were never read or printed.

## 1. Deliverables (stable names in `demo\`)

| Deliverable | Bytes | SHA-256 |
|---|---:|---|
| `onyx_v1_demo_90s.json` (storyboard source) | 11,034 | `212bfce999f955769f0bfc7a7f21fe27bcfa5cc248f3f90ae79b2ea4edbceea3` |
| `onyx_v1_demo_720p.mp4` | 5,800,026 | `896f74e9d88cc9749ee2c9f88a26d900e0e58d69248b0f9f2156fe87d6f5fcd8` |
| `onyx_v1_demo_720p.meta.json` | 898 | `68b578cad2e94005c7cf8e2cd73c021b1954da930f6e08385ee959f1f729ccac` |
| `onyx_v1_demo_720p.srt` | 1,539 | `664ccb0bf80dae390dd995f9ce276960ba3c1df578e2523cf14c80af1e9a762f` |
| `onyx_v1_demo_720p.png` (poster) | 315,225 | `6d2eefda54b9b0830e628b4ae4c459b55e3ffde05d2a487ed605c609b7be6681` |

All stable-name copies were verified byte-identical to their original generated files in `LocalCompanion\data\videos`. Original generated files remain untouched.

### Source-to-stable name map

| Original file in `LocalCompanion\data\videos` | Stable copy in `demo\` |
|---|---|
| `20261228-225948_onyx-v1-0-demo-90s.mp4` | `onyx_v1_demo_720p.mp4` |
| `20261228-225948_onyx-v1-0-demo-90s.meta.json` | `onyx_v1_demo_720p.meta.json` |
| `20261228-225948_onyx-v1-0-demo-90s.srt` | `onyx_v1_demo_720p.srt` |
| `20261228-225948_onyx-v1-0-demo-90s.png` | `onyx_v1_demo_720p.png` |

**Meta naming note:** the copied `.meta.json` is byte-identical to the renderer original, so its internal `filename`, `srt_filename`, `poster_filename`, and `file_path` fields still name the original LocalCompanion files (`20261228-225948_onyx-v1-0-demo-90s.*`). This mapping is the stable name map. The meta records `resolution: "1280x720"`, `design_resolution: "1920x1080"`, `duration: 89.0`, `fps: 30`, `has_audio: true`, `audio_warning: ""`, `audio_warnings: []`, and `voice: "en-ZA-LukeNeural"`.

### Superseded artifacts removed

The previous 720p flagship render (`20261228-224824_onyx-v1-0-demo-90s.*`, stable copy hash `45afe8c3d6efb41590363b1865105568e2ec7dda0f3896925c6faa6e2221eb48`, 7,976,993 bytes) was superseded by this static-typography render; its original remains untouched in `LocalCompanion\data\videos`. The earlier 1080p flagship render (`onyx_v1_demo_1080p.mp4/.meta.json/.srt/.png`, source `20261228-222100_onyx-v1-0-demo-90s.*`) and the vertical social teaser (`onyx_v1_teaser_1080x1920.mp4/.meta.json/.srt/.png`, storyboard `onyx_v1_teaser_45s.json`, source `20261228-222704_onyx-v1-0-teaser-45s-vertical.*`) were superseded earlier and deleted from `demo/`. Their originals remain untouched in `LocalCompanion\data\videos`. The old 1080p render used `yuvj420p`; the current 720p render uses standard `yuv420p` and is the only demo video in the repository.

## 2. Render command and static typography fix

Run from `C:\Users\Sipho\Documents\Projects\LocalCompanion`:

```powershell
py iris_video_pro_render.py --storyboard C:\Users\Sipho\Documents\Projects\Dual-key-protocol\demo\onyx_v1_demo_90s.json --out-dir C:\Users\Sipho\Documents\Projects\LocalCompanion\data\videos --voice en-ZA-LukeNeural --output-resolution 1280x720
```

- **Exit status:** 0
- **Render time:** 96 s (~1m36s; output timestamps 22:59:48-23:01:24 local), 2,670 frames at 30 fps
- **Design vs output:** storyboard design resolution 1920x1080; rendered downscaled to 1280x720 via `--output-resolution 1280x720`

**Static typography fix:** the updated renderer (`LocalCompanion\iris_video_pro_js.py`, already updated before this task and not modified here) sets the active scene `transform: none` and uses an opacity-only 0.30 s smooth scene fade; `.reveal` / `.cmd` elements are also opacity-only. There is no `translateY`, `scale`, or shiver motion on held scenes, so text blocks stay pixel-stable while only progress, captions, and reveal opacity may change.

**Frame-stability verification:** extracted frames from the new MP4 at t=20.0 s and t=21.0 s (inside the held `architecture` scene) with ffmpeg and compared them. Above the bottom progress bar, phase correlation found `dx=0.000 px`, `dy=0.000 px`; the bright-text mask IoU was 0.99988 with identical bounding box `(51,29)-(1225,676)` and centroid difference `< 0.02 px`; PSNR was 54.69 dB (small H.264 edge/compression noise only). Between the two timestamps only the bottom progress bar changed; static text did not move or shift subpixel.

## 3. Storyboard (`onyx_v1_demo_90s.json`, 8 scenes, 89.000 s)

Design resolution 1920x1080, 30 fps, rendered at 1280x720.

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

Rich fields included per scene: `kicker`, `headline`, `body`, `terminal` / `diagram` / `metrics` as applicable, 2 `captions`, `narration`, `duration`, `transition`. Narration fits every scene with 0 TTS warnings.

## 4. Output verification

| Check | `onyx_v1_demo_720p.mp4` |
|---|---|
| Exists / size | Yes / 5,800,026 bytes |
| Container / video codec | MP4 / H.264 High, `yuv420p`, color range `tv` (standard limited range; not `yuvj420p`), bt470bg, progressive |
| Resolution / aspect | 1280x720 (16:9), SAR 1:1, DAR 16:9 |
| FPS / frames | 30 fps / 2,670 frames |
| Duration (ffprobe) | 00:01:29.00 (89.000 s) |
| Video bit rate | 388 kb/s (overall 521 kb/s) |
| Meta duration / resolution / fps | 89.0 / 1280x720 / 30 (design 1920x1080) |
| Audio stream | AAC LC, 48000 Hz, stereo, ~124 kb/s, 4,173 frames |
| Audio present / warnings | `has_audio=true`, `audio_warning=""`, `audio_warnings=[]` |
| Audio level (volumedetect) | mean -27.1 dB, max -6.5 dB (not silent) |
| Voice | `en-ZA-LukeNeural` |
| SRT | 8 blocks, monotonic, 00:00:00.000 -> 00:01:29.000 |
| Poster | exists, PNG 1280x720, 315,225 bytes |
| Copied meta | byte-identical to renderer meta |
| Static typography / frame stability | t=20 s vs t=21 s: 0.000 px shift (phase correlation), bright-text mask IoU 0.99988, identical text bbox, PSNR 54.69 dB above progress bar; only progress bar changed |

SRT scene starts: 0.000, 6.000, 16.000, 27.000, 42.000, 59.000, 71.000, 81.000 s. All block starts/ends are strictly increasing and non-overlapping.

## 5. Narration and audio status

- **Voice:** `en-ZA-LukeNeural` succeeded for all 8 scenes; no fallback voice (`en-US-AndrewNeural` / `en-GB-RyanNeural`) and no silent fallback needed.
- **Audio status:** real TTS narration in the MP4; `audio_warnings` empty; `audio_warning` empty; non-silent level verified.
- **Per-scene audio fit:** audio durations (s) 5.06, 8.42, 9.74, 14.47, 16.12, 9.79, 9.14, 7.51 vs scene durations 6, 10, 11, 15, 17, 12, 10, 8.

## 6. Validation and secret scan

- **Storyboard validation:** JSON parses, passes renderer `normalize_storyboard` and render pipeline, and uses only supported layouts.
- **Secret scan:** scanned the storyboard plus copied `.srt` and `.meta.json` files for `sk-/pk-/rk-/ak-` key tokens, `Bearer` tokens, secret/password/api-key/token assignments, SSN-like values, long base64 tokens, and `.env` references; also scanned printable strings of the MP4 for key/token/`.env`/PEM markers.
  - **Result:** 0 real secret findings. The only hit is the explicitly fake demo SSN `000-00-0000` in `onyx_v1_demo_90s.json` (allowed; labelled "fake" / "Client SSN: 000-00-0000").
  - The terminal scene contains only a placeholder line: `<generated passphrase shown once, never logged or recorded>`; no real passphrase, recovery mnemonic, token value, or key appears in any artifact.
  - Copied `.srt`, `.meta.json`, and MP4 printable strings: clean (0 findings).
  - `.env` was never read or printed; no API keys were used for this render.

## 7. Final 3-minute full tour deliverable

Added a second, longer single-video cut while keeping the 89-second trailer:

- **Stable file:** `demo/onyx_v1_demo_180s.mp4` — 11,887,783 bytes, SHA-256 `EB54A63991F2C47063A9771579D33615AFBEB1E29C9789B6C03B4713DDEC91FE`
- **Companions:** `onyx_v1_demo_180s.meta.json` (1,007 B, SHA-256 `C595989BA71EC32CA70174FF185FC84EE74EB59CD4992ABC72BA8448EABDCCE1`), `onyx_v1_demo_180s.srt` (2,804 B, SHA-256 `16CD01A1656B78CC80B35815E3880FD0C2368FCD25301938F1AB3402A4677936`), `onyx_v1_demo_180s.png` (314,619 B, SHA-256 `0E57777A2A3AF4C4AA957929ADBE9CA79E98C04466264E91D004D5D19F89F335`), storyboard `onyx_v1_demo_180s.json` (17,238 B, SHA-256 `32362960C4DF32C777024EC8A90047B1CECCD9D41D99DBEE80208F163106CC0F`).
- **Source original:** `LocalCompanion\data\videos\20261230-143303_onyx-v1-0-full-flagship-demo-3min.{mp4,meta.json,srt,png}` (copied byte-identical; meta retains original internal filenames).
- **Render:** `py iris_video_pro_render.py --storyboard C:\Users\Sipho\Documents\Projects\Dual-key-protocol\demo\onyx_v1_demo_180s.json --out-dir C:\Users\Sipho\Documents\Projects\LocalCompanion\data\videos --voice en-ZA-LukeNeural --output-resolution 1280x720`; exit 0.
- **Media:** 182.06s (~3:02), 1280x720, 30fps, H.264 High `yuv420p` (tv/bt470bg, progressive), AAC LC 48kHz stereo ~116 kb/s; narration `en-ZA-LukeNeural`, `has_audio=true`, no audio warnings.
- **Scenes (13):** title, problem hook, Aegis Seal v2 architecture, safe passphrase UX, SLIP-0039 recovery, operator CLI + Kilo/Antigravity MCP install, SQLite WAL ledger hardening, live MCP flow proof, Mode-1 vs Mode-2 Lenses + attenuation, Obsidian Codex tokenizer audit, verified metrics, honest threat model, CTA. Uses the same static typography JS fix (opacity-only fades, no translate/scale).
- **Secret scan:** 0 real secret findings; only the explicitly fake `000-00-0000` demo PII sentinel appears. No passphrases, recovery mnemonics, API keys, or `.env` contents.
