# Pipeline

Consolidated orchestration scripts that tie together the agenda scraper (Node.js), transcript processor (Python), and Eleventy site build into a single, reproducible workflow.

## Prerequisites

| Requirement       | Location                             | Setup                                                                                                 |
| ----------------- | ------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| Python 3.12+ venv | `transcript-cleaner/processor/venv/` | `cd transcript-cleaner/processor && python3 -m venv venv && venv/bin/pip install -r requirements.txt` |
| Node.js 20+       | System                               | `nvm use 20`                                                                                          |
| Site deps         | `site/node_modules/`                 | `cd site && npm install`                                                                              |
| Entity databases  | `transcript-cleaner/processor/data/` | `./pipeline/rebuild-entities.sh`                                                                      |
| YouTube API key   | `$YOUTUBE_API_KEY` env var           | [Google Cloud Console](https://console.cloud.google.com/)                                             |
| FFmpeg + yt-dlp   | System                               | `brew install ffmpeg yt-dlp`                                                                          |

## Quick Start

```bash
# 1. See what's available to process
python3 pipeline/discover.py

# 2. Process a single meeting
npm run archive -- 2025-11-13
# (or: ./pipeline/archive-meeting.sh 2645 2025-11-13)

# 3. Or auto-process all new meetings
python3 pipeline/discover.py --process
```

> **Python environment:** The pipeline scripts auto-detect and re-exec under the
> processor venv (`transcript-cleaner/processor/venv/`), so `python3 pipeline/discover.py`
> works without manual activation. You can also source the venv explicitly:
>
> ```bash
> source pipeline/activate.sh   # activates venv, makes `python` available
> python pipeline/discover.py   # now works
> ```

## Scripts

### `discover.py` — Find unprocessed meetings

Scrapes the [tampagov transcript index](https://apps.tampagov.net/cttv_cc_webapp/), compares against the SQLite database, and reports meetings that have transcripts available but haven't been processed yet.

```bash
# List unprocessed meetings
python pipeline/discover.py

# Auto-process all of them
python pipeline/discover.py --process

# Fetch more historical pages
python pipeline/discover.py --pages 5

# Filter to a date
python pipeline/discover.py --date 2026-02-19

# JSON output for scripting
python pipeline/discover.py --json
```

### `archive-meeting.sh` — End-to-end single meeting

Invoke via `npm run archive -- <date>` from the project root, or call the script directly.

Chains all pipeline steps for one meeting:

0. **Agenda final check** — re-runs `agenda-scraper/process-agenda.sh <date>` (scrape → R2 mirror → reconcile → Markdown) and reports what changed since the last weekday run plus any supporting document still lacking a `mirroredUrl`. Catches documents the clerk attaches around/after the meeting. Date mode only; `--skip-agenda` to opt out; standalone: `./pipeline/agenda-final-check.sh <date>`.
1. **Scrape** — Download ALL CAPS transcript from tampagov.net
2. **Capitalize** — Convert to sentence case (about 10 seconds)
3. **Video** — YouTube search → Whisper offset → gap detection
3b. **Verify offsets** — `scripts/audit-video-offsets.py --tid` (span vs. duration, part boundaries) then `scripts/verify-offset.py --tid` (transcribes a mid-meeting window per video part and measures real drift). Fails the run (no DB/site rebuild) if any part is WRONG/NO-MATCH or SUSPECT (>15s). The matcher can save a confidently wrong offset — 2026-08-26 found seven archived meetings off by 2–140 min — so this is the check that keeps bad `?t=` links off the site. `--skip-verify` to opt out.
    The verdict is written to `video_mapping_<pkey>.json` as `verification.status` (`pass` / `fail` / `skipped`) by `scripts/record-offset-verification.py`. `build-db.js` imports the transcript but **no videos** for a `fail` mapping, so a bad offset stays off the site even if the DB is rebuilt by a later run. Re-running the matcher clears the record; re-verify with `scripts/verify-offset.py --tid <pkey> --strict` then `scripts/record-offset-verification.py --tid <pkey> --status pass`.
4. **Database** — Rebuild SQLite from all agenda + transcript data
5. **Site** — Regenerate Eleventy HTML
6. **Git sync** — commits the run's output (Step 0 agenda files, both transcripts, one `video_mapping_<pkey>.json` per pkey) as `data(archive): M/D/YY meeting` and pushes. The run also fast-forwards from origin before Step 0 and refuses to start if local and origin have diverged, so a local run is never left unpushed under the nightly scrape (the 9/29/26 merge conflict). `--no-sync` skips both ends. `process-agenda.sh` does the same for agenda runs (`data(agenda): update M/D/YY agenda`). Shared logic and tests: `pipeline/git-sync.sh`, `scripts/test/git-sync.test.js`.

```bash
# Full pipeline
npm run archive -- 2025-11-13

# Skip video step (no YouTube key, or video not posted yet)
npm run archive -- 2025-11-13 --skip-video

# Skip the offset verification gate (Step 3b) — only if you've checked by hand
npm run archive -- 2025-11-13 --skip-verify

# Skip site rebuild (batch processing — rebuild once at end)
npm run archive -- 2025-11-13 --skip-site

# Override meeting type
npm run archive -- 2025-11-13 --meeting-type CRA

# Skip the git fast-forward first and the commit + push at the end
npm run archive -- 2025-11-13 --no-sync

# Preview without executing
npm run archive -- 2025-11-13 --dry-run

# Direct invocation with explicit pkey still works
./pipeline/archive-meeting.sh 2645 2025-11-13
```

Each step is **idempotent** — if the output file already exists, that step is skipped.

### `transcript_lookup.py` — Transcript ID resolver

Scrapes the tampagov transcript index to build a mapping of `(date, meeting_type) → transcript pkey`. Used by `discover.py` and can also be used standalone.

```bash
# List recent transcripts
python pipeline/transcript_lookup.py

# Find transcript pkey for a specific date
python pipeline/transcript_lookup.py --date 2026-02-19

# Match against OnBase meetings in DB
python pipeline/transcript_lookup.py --match-db

# Show only unprocessed
python pipeline/transcript_lookup.py --unprocessed

# JSON output
python pipeline/transcript_lookup.py --json
```

### `build-site.sh` — Rebuild database and site

Quick rebuild without re-processing transcripts. Use after manual edits to agenda data or templates.

```bash
./pipeline/build-site.sh              # Full rebuild
./pipeline/build-site.sh --db-only    # Database only
./pipeline/build-site.sh --year 2026  # Filter to year (agendas, transcripts and videos)
./pipeline/build-site.sh --deploy     # Rebuild + deploy to Cloudflare Pages
```

`scripts/build-db.js` builds into `meetings.db.building` and renames it over `data/meetings.db` only when every step succeeds, so an interrupted build never leaves a half-empty database. `--output <path>` builds somewhere else (scratch comparisons). Addendum meetings are folded into their parent meeting's items rather than becoming meetings of their own; the build log lists each fold and any same-day meetings of the same type it kept.

### `rebuild-entities.sh` — Update the capitalizer's word lists

Recounts how the agendas write each word and refreshes the acronyms, streets and speaker roster (about 20 seconds). Run this when new agendas are scraped so the capitalizer knows their names.

```bash
./pipeline/rebuild-entities.sh
```

## Data Flow

```
tampagov.net         OnBase (Hyland)
  │ transcript         │ agenda
  │ pkey=2645          │ id=2785
  ▼                    ▼
┌──────────┐    ┌──────────────┐
│ scrape   │    │ agenda-scraper│
│ (Python) │    │ (Node.js)    │
└────┬─────┘    └──────┬───────┘
     │                 │
     ▼                 ▼
  transcript_       data/*.json
  2645_date.json       │
     │                 │
     ▼                 │
┌──────────┐           │
│capitalize│           │
│ (lists)  │           │
└────┬─────┘           │
     │                 │
     ▼                 │
  processed_           │
  transcript_          │
  2645_date.json       │
     │                 │
     ▼                 │
┌──────────┐           │
│ video    │           │
│(Whisper) │           │
└────┬─────┘           │
     │                 │
     ▼                 ▼
┌─────────────────────────┐
│ build-db.js             │
│ match by (date, type)   │
│ → meetings.db           │
└───────────┬─────────────┘
            │
            ▼
      ┌──────────┐
      │ Eleventy │
      │ → _site/ │
      └────┬─────┘
           │
           ▼
    ┌──────────────┐
    │ wrangler     │
    │ pages deploy │
    └──────────────┘
```

## Meeting ID Systems

The project uses two separate ID systems:

- **OnBase ID** — From Hyland agenda system (e.g., `2785`). Used for agenda JSON filenames.
- **Transcript pkey** — From tampagov.net (e.g., `2645`). Used for transcript filenames.

These are matched in `build-db.js` by `(date, meeting_type)` key, then by date alone when exactly one agenda meeting on the date is still unclaimed. When two agenda meetings and two transcripts share a date with nothing to tell them apart (the two 2025-08-11 budget workshops), the build logs the case as ambiguous and the pairing goes in `TRANSCRIPT_MEETING_OVERRIDES` in `build-db.js`. The `transcript_lookup.py` script automates this discovery.

## Typical Workflows

### After a Thursday meeting

```bash
# 1. Scrape new agenda (if not already done)
cd agenda-scraper && node json-scraper.js

# 2. Discover and process new transcript
python pipeline/discover.py --process

# 3. Deploy to Cloudflare Pages
npm run deploy    # cd site && wrangler pages deploy (must run from site/ so functions/ is bundled)
```

### Historical backfill

```bash
# Fetch 10 pages of transcript index (~150 meetings)
python pipeline/discover.py --pages 10 --process --skip-video
```

### Just rebuild the site

```bash
./pipeline/build-site.sh

# Rebuild and deploy in one step
./pipeline/build-site.sh --deploy
```
