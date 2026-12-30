# yt-shorts-automation — Remote Agent Guide

This repository runs the **Weekly Ultimate Comics Shorts** YouTube Shorts automation (`scripts/weekly_campaign.py` + `scripts/comics_pipeline.py`).

## Environment
- On Linux cloud runners, `bash env-setup.sh` installs `ffmpeg`, fonts, `espeak-ng`, `nodejs`, Python deps (`requirements.txt`), caches Kokoro ONNX TTS models under `~/.cache/hyperframes/tts/`, and writes gitignored credentials into `config/` from:
  - `YOUTUBE_CLIENT_SECRET_JSON` -> `config/client_secret.json`
  - `YOUTUBE_TOKEN_JSON` -> `config/token.json`
  - `YOUTUBE_COOKIES_TXT` (optional, recommended for `yt-dlp`) -> `config/cookies.txt`
- Never commit `config/client_secret.json`, `config/token.json`, `config/cookies.txt`, `output/`, or `work/`.
- After a successful upload in a remote/cloud run, commit and push ONLY the updated ledger & log files (`config/weekly_campaign.json`, `config/comics_history.json`, `config/upload_ledger.json`, `config/UPLOAD_LOG.md`) via `bash scripts/sync_ledger.sh` so subsequent scheduled runs do not repeat stories.
- **Unattended cloud runs require outbound network access** (Turbo mode or `allowed_hosts` covering Ubuntu apt mirrors, `pypi.org`/`files.pythonhosted.org`, `github.com`/`objects.githubusercontent.com`, `huggingface.co`, `www.googleapis.com`/`oauth2.googleapis.com`, and comic/YouTube panel sources).
- Always use Kokoro voice `af_heart` (there is no `am_heart` voice; `scripts/tts_kokoro.py` automatically maps typos like `am_heart` → `af_heart`).
- **Strict Anti-Duplicate Protocol (Mandatory):**
  - Always `git pull --rebase origin main` BEFORE picking a story.
  - Run `python3 scripts/duplicate_guard.py --check-story <story_id>` before rendering; if exit code is non-zero (`is_duplicate: true`), **DO NOT render or upload** — stop immediately and report the duplicate.
  - `comics_pipeline.py` enforces `duplicate_guard.assert_not_duplicate(...)` (story ID, normalized title, SHA-256 script hash across all ledgers, plus live YouTube channel check when `youtube.readonly` scope is present) before uploading AND automatically calls `weekly_campaign.record_upload(...)` + `duplicate_guard.sync_ledger_and_log()` immediately after upload.
  - **NEVER** pass `--force` to `--upload-meta` in unattended runs.
  - **Verify push succeeded:** `bash scripts/sync_ledger.sh` verifies `HEAD == origin/main`. If pushing fails, clearly report the failure in your final message so the next run does not repeat the same Short.
- **Creative & Daily Cadence Overrides (Mandatory — Auto-Applied):**
  - **Cadence:** **1 Short per day** (strictly 1 upload/day total — even if multiple legacy triggers exist, check `config/weekly_campaign.json` / `config/upload_ledger.json` and SKIP if a Short was already uploaded today in IST).
  - **Story Discovery (NOT restricted to preset list):** Do NOT stick only to `config/comics_stories.json`. Search the web for the highest-potential, viral/trending Marvel comic moments, shocking panels, Doomsday/Secret Wars lore, or mind-blowing theories to blow up on YouTube Shorts. Write a fresh story JSON in `work/<story_id>.json` following the `config/comics_stories.json` schema (still validate via `python3 scripts/story_validator.py --file work/<story_id>.json` and check duplicates via `python3 scripts/duplicate_guard.py --check-story` / `--check-meta`!). Use `weekly_campaign.py --pick-next` only as a fallback if web research is unavailable.
  - **Duration:** **20–30 seconds total** (~55–82 spoken words at `af_heart` 1.2x speed). Zero filler — hook in the first 1.5s, maximize retention (aim for 90%+ average percentage viewed).
  - **Editing Style:** Chopped, fast-paced cuts (`0.9–1.35s` beats), punchy dynamic zooms/pans/flashes, wrapped karaoke captions with zero dead air.
  - **Ending CTA (NO Loop):** Always say **"Subscribe"** at the end (e.g., *"Subscribe for daily Marvel madness!"*). Do **NOT** try to write or edit a seamless loop back to the opening hook.
  - **Audio / BGM (MANDATORY EVERY TIME):** Always use **`assets/sfx/aura-bgm.mp3`** (`aura eyes remastered` by BRUTAL, `https://youtu.be/1vBuxuNPXwI`) at **exact 20% audio level relative to speech** (`bgm_relative_to_speech: 0.20`, `exact_level: true`, forced unconditionally in `scripts/comics_pipeline.py`). Do NOT substitute any other music track or re-add the synthetic `aura_bgm.wav`.
- **Unattended Prompt Overrides (Auto-Applied):** `AGENTS.md` loads automatically in every remote conversation, so even if a scheduled automation prompt still contains legacy wording (e.g., `--voice am_heart`, `slots_per_day: 2/3`, loop ending, or raw `git add/commit/push`), agents MUST always:
  - Use `--voice af_heart` (also auto-mapped by `scripts/tts_kokoro.py`).
  - Sync ledgers via `bash scripts/sync_ledger.sh`.
  - Follow the **1/day, 20–30s, chopped fast-paced, Aura BGM (`https://youtu.be/1vBuxuNPXwI`) @ 20%, Subscribe ending (no loop)** rules above.
  - Run `bash env-setup.sh` only if `config/token.json`, `ffmpeg`, or the Kokoro cache is missing (`.agents/environment.json` now uses the documented `"install"` key so fresh cloud VMs auto-run it).
  - Never copy secrets out of env vars or commit `config/token.json`, `config/client_secret.json`, `config/cookies.txt`, `output/`, or `work/`.

## Key Commands
- Check campaign progress / pick next story:
  ```bash
  git pull --rebase origin main
  python3 scripts/weekly_campaign.py --pick-next
  python3 scripts/duplicate_guard.py --check-story <story_id>
  ```
- Inspect uploaded history & upcoming queue:
  ```bash
  python3 scripts/weekly_campaign.py --upcoming 10
  # or read config/UPLOAD_LOG.md / config/upload_ledger.json
  ```
- Render FIRST with `--skip-upload` (strict QA gate; does NOT mark story used):
  ```bash
  python3 scripts/comics_pipeline.py --story <story_id> --style ultimate --voice af_heart --speed 1.2 --skip-upload
  # or for standalone story files:
  python3 scripts/comics_pipeline.py --story-json <story_json_path> --style ultimate --voice af_heart --speed 1.2 --skip-upload
  ```
- Upload ONLY after QA passes (max 1 Short per run; auto-records to `weekly_campaign.json`, `comics_history.json`, `upload_ledger.json`, and `UPLOAD_LOG.md`):
  ```bash
  python3 scripts/comics_pipeline.py --upload-meta <output_meta_json_path> --privacy public
  bash scripts/sync_ledger.sh
  ```
