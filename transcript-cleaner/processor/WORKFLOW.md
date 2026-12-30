# Transcript Processing Workflow

How to process Tampa City Council meeting transcripts and match them to YouTube video recordings.

## Overview

The pipeline has two phases:

1. **Transcript processing** — Scrape raw ALL CAPS transcript, convert to sentence case with NER
2. **Video matching** — Find YouTube videos, calculate time offsets via Whisper, detect multi-part gaps

For day-to-day use, `pipeline/archive-meeting.sh` (via `npm run archive`) runs the entire pipeline end-to-end. For batch discovery of new meetings, use `pipeline/discover.py`.

## Environment Setup

All Python code runs from a single venv at `transcript-cleaner/processor/venv/`. **Always activate before running any command below.**

```bash
# From project root
source pipeline/activate.sh
cd transcript-cleaner/processor

# Or directly
cd transcript-cleaner/processor
source venv/bin/activate
```

Verify: `python3 -c "import dotenv, onnxruntime; print('ok')"`

### Prerequisites

- Python 3.12+
- `YOUTUBE_API_KEY` environment variable (in `.env` or exported)
- OpenAI Whisper, yt-dlp, and FFmpeg installed
- Case tagger model: `python -m src.case_tagger` once (about 210 MB)

## Quick Start

### Process a single meeting (end-to-end)

```bash
# From project root
npm run archive -- <date>
# (equivalent to ./pipeline/archive-meeting.sh <date>)
```

The script auto-discovers the transcript pkey from tampagov.net. If multiple transcripts exist for that date (e.g., CRA + regular), it will list them and ask you to specify:

```bash
./pipeline/archive-meeting.sh <pkey> <date>
```

This runs scrape → capitalize → video pipeline → rebuild DB → rebuild site. Use `--skip-video` to skip video offset matching, or `--skip-site` to skip DB/site rebuild.

### Discover and process new meetings

```bash
python3 pipeline/discover.py             # list unprocessed meetings
python3 pipeline/discover.py --process   # auto-process all discovered meetings
```

## Manual Steps

When you need finer control, run each step individually. All commands assume working directory is `transcript-cleaner/processor/` with venv activated.

### 1. Scrape Transcript

Downloads the official transcript from tampagov.net in ALL CAPS format.

```bash
python3 src/scraper.py <pkey> <date>
```

**Output:** `data/transcripts/transcript_<pkey>_<date>.json`

### 2. Capitalize Transcript

Converts ALL CAPS to sentence case using the word lists in `data/` and a small local case tagger; the order they apply in is at the top of `src/capitalize_transcript.py`. About 10 seconds per transcript. `--no-tagger` uses the lists alone.

Check a change before publishing it: `venv/bin/python scripts/build/capitalizer_report.py` re-capitalizes every raw transcript into a temp directory and compares it with `data/processed/` (failure-class counts, an over-capitalization watch list, top word changes, a diff sample). `venv/bin/python -m pytest tests/test_capitalizer.py` pins the rules.

```bash
python3 src/capitalize_transcript.py \
  data/transcripts/transcript_<id>_<date>.json \
  data/processed/processed_transcript_<id>_<date>.json
```

### 3. Video Pipeline (unified)

Finds YouTube videos, calculates Whisper offsets, and detects multi-part gaps in one command. This is what `archive-meeting.sh` calls internally for the video phase.

```bash
python3 scripts/build/process_video.py <pkey> <date>
```

**What it does (in order):**

1. Locates the processed transcript (falls back to raw if needed)
2. Auto-detects meeting type (CRA, Workshop, Evening, City Council)
3. Searches YouTube for matching videos; creates `data/video_mapping_<id>.json`
4. For multi-part meetings: detects transcript gaps and saves `transcript_start_time` to the mapping — this must happen before offset matching so Part 2+ uses the correct transcript baseline
5. For each video part: calculates a smart audio sample window, transcribes with Whisper, matches to official transcript, and saves `offset_seconds` to the mapping
6. Prints a summary

**Options:**

| Flag                  | Default     | Purpose                                                 |
| --------------------- | ----------- | ------------------------------------------------------- |
| `--meeting-type TYPE` | auto-detect | Override: CRA, Workshop, Evening, City Council          |
| `--model NAME`        | `small`     | Whisper model: tiny, base, small, medium                |
| `--min-gap N`         | 10          | Shortest pause that can be a video boundary; the video lengths pick which |
| `--dry-run`           | off         | Show plan without making API calls or downloading audio |
| `--skip-fetch`        | off         | Use existing video mapping only (no YouTube API call)   |

**Output:** `data/video_mapping_<id>.json` with `offset_seconds` and (for multi-part) `transcript_start_time` populated.

**YouTube download dependency (2026-08):** the audio-sample download requires
yt-dlp **nightly** (`venv/bin/pip install -U --pre yt-dlp`), the
`bgutil-ytdlp-pot-provider` pip plugin (same venv), its token-generator
checkout at `~/bgutil-ytdlp-pot-provider`, and node ≥20 on PATH (configured in
`~/.config/yt-dlp/config`). Without PO tokens YouTube 403s downloads
intermittently. `src/youtube_audio.py` finds that yt-dlp, activated or not, and
stops if any of it is missing. Health check:
`venv/bin/yt-dlp -v --simulate <url> 2>&1 | grep "PO Token Providers"` →
must list `bgutil:script-node-… (external)`. Update commands are
under "yt-dlp maintenance" below.

**If YouTube refuses the audio**, `process_video.py` stops, places the videos by when
their streams started where it can, and exits 3. Run it again a few days later to
measure them. See [docs/VIDEO_PIPELINE.md](docs/VIDEO_PIPELINE.md) ("Asking YouTube
for audio").

#### yt-dlp maintenance

YouTube requires PO tokens now; the setup (2026-08-17) is: yt-dlp **nightly**
+ the bgutil plugin in the processor venv + a token-generator script at
`~/bgutil-ytdlp-pot-provider` + `~/.config/yt-dlp/config` (node JS runtime).
The scripts use the venv's copy whether or not it is activated, and stop with an
error if any of those pieces is missing. They never use Homebrew's yt-dlp, which
has no token plugin. Monthly-ish, or whenever downloads start 403ing again:

```bash
# from transcript-cleaner/processor
venv/bin/pip install -U --pre yt-dlp
venv/bin/pip install -U bgutil-ytdlp-pot-provider
cd ~/bgutil-ytdlp-pot-provider && git pull && cd server && npm ci && npx tsc
```

(`--pre` matters: the stable channel lags the YouTube arms race.) Health
check: `venv/bin/yt-dlp -v --simulate <any council video> 2>&1 | grep "PO Token
Providers"` should list `bgutil:script-node-… (external)`. The download step
also retries 3× on its own before giving up.

**When YouTube asks us to "confirm you're not a bot"** (12/23/26 and 12/29/26), the
scripts stop at once and none of them asks again for 5 days. The date is in
`~/.cache/tampa-meetings/youtube/refused.json`. Let it run out: deleting the file
early will probably get another refusal. Don't answer it with your Google account's
cookies; yt-dlp warns that can get the account banned.

### 4. Rebuild Database and Site

After processing transcripts and/or video mappings, rebuild the SQLite database and Eleventy site so changes appear on the published site. This is automatic when using `archive-meeting.sh`, but must be run manually when you've processed videos individually or fixed data by hand.

```bash
# From project root
./pipeline/build-site.sh              # Rebuild DB + site
./pipeline/build-site.sh --deploy     # Rebuild + deploy to Cloudflare Pages
./pipeline/build-site.sh --db-only    # Rebuild DB only
./pipeline/build-site.sh --year 2026  # Only import 2026 meetings

# Or run each step directly
node scripts/build-db.js              # Rebuild SQLite from JSON + video mappings
cd site && npx @11ty/eleventy         # Regenerate HTML pages
npm run deploy    # cd site && wrangler pages deploy — must run from site/ so functions/ is bundled
```

`build-db.js` reads processed transcripts and `video_mapping_*.json` files, imports them into `data/meetings.db`, and links videos to meetings via `transcript_source_id`. The Eleventy build then reads from the database to generate meeting pages with embedded video players.

## How Offset Matching Works

### Smart audio sampling

`calculate_smart_duration()` picks the audio window to transcribe (rules pinned in `tests/test_smart_duration.py`):

- **Part 1:** always captures from the video start, so the word-anchor matcher can pin the transcript's opening lines. The length is 5 min pre-roll + (first speech − scheduled start) + 3 min, capped by chapter[1] when that comes earlier, clamped to 10–25 minutes. Meetings outside the 9 AM / 5 PM schedules get the 10-minute default.
- **Part 2+:** centers on the first content chapter — starts 1 minute before chapter[1] and captures 6 minutes; with no usable chapter, 15 minutes from the start.

### Word anchors first

With word-level timestamps (faster-whisper), the matcher first tries to anchor the opening words of each official segment in the Whisper word stream. Three agreeing anchors, or two within 2 s of each other, give the offset directly; otherwise it falls back to n-gram matching below.

### Candidate filtering

Whisper segments pass through three filters before matching:

- `no_speech_prob ≤ 0.5` — skip segments Whisper flags as likely non-speech
- `≥ 85% ASCII` — catch garbled/hallucinated non-English text from silent sections
- `≥ 4 content words` — after stop word removal, need enough substance to match

### Matching and cross-validation

Each candidate is scored against official transcript segments using 3-gram overlap. When multiple candidates match, their implied offsets are clustered (±30s tolerance), and the cluster with the most independent supporting candidates wins; a Whisper candidate that matches official segment 0 directly is preferred when it agrees with the cluster (audio checks in Sept 2026 showed it beats the median).

### Part 2+ baseline adjustment

For Part 2+ videos, the matcher filters official transcript segments to only those at or after `transcript_start_time` and uses that as the time baseline. Without this, the offset math would use morning session timing for an afternoon video.

## Directory Structure

```
transcript-cleaner/processor/
├── src/                              # Source modules
│   ├── scraper.py                    # Scrapes transcripts from tampagov.net
│   ├── capitalize_transcript.py      # ALL CAPS → sentence case with NER
│   ├── meeting_type_detector.py      # Auto-detects CRA/Workshop/Evening/CC
│   ├── youtube_fetcher.py            # YouTube Data API search
│   └── transcript_gap_detector.py    # Detects multi-part boundaries
├── scripts/build/
│   ├── process_video.py              # Unified video pipeline
│   ├── match_whisper_to_transcript.py # Whisper offset calculation
│   └── transcribe_with_whisper.py    # Whisper transcription (called internally)
├── data/
│   ├── transcripts/                  # Raw ALL CAPS transcripts
│   ├── processed/                    # Capitalized transcripts
│   ├── whisper_cache/                # Cached Whisper transcriptions
│   ├── video_mapping_<id>.json       # YouTube video metadata + offsets
│   ├── standard_entities.json        # Entity database for capitalization
│   ├── agenda_vocabulary.json        # How the agendas write each word
│   ├── capitalization_config.json    # Case conversion rules
│   └── meetings_metadata.json        # Meeting schedule/type hints
└── venv/                             # Python virtual environment
```

### Whisper cache naming

Cache files encode the sample parameters:

- `<video_id>_base.json` — full video, base model
- `<video_id>_base_skip414s_300s.json` — skipped to 414s, captured 300s
- `<video_id>_small_10min.json` — 10-minute sample, small model

## Troubleshooting

### "No meaningful speech found in Whisper output"

The Whisper sample window likely landed on countdown music or silence. For Part 2+ videos this is handled automatically via chapter-based skip, but if chapters are missing, try re-running with `--no-cache` to force a fresh transcription.

### "Could not find Whisper text in official transcript"

- Verify you're using the **processed** (capitalized) transcript, not the raw ALL CAPS version
- Try `--model small` for better transcription quality at the cost of speed

### "No videos found for date"

- Meeting type may be wrong — try `--meeting-type CRA` or `--meeting-type "City Council"`
- Some dates have morning and evening sessions with different pkeys
- Older videos use abbreviated titles ("TCC"); the legacy fallback handles these

### Pipeline scripts

| Script                         | Purpose                                             |
| ------------------------------ | --------------------------------------------------- |
| `pipeline/archive-meeting.sh`  | End-to-end: scrape → capitalize → video → DB → site |
| `pipeline/discover.py`         | Find unprocessed meetings, optionally auto-process  |
| `pipeline/activate.sh`         | Activate the shared Python venv                     |
| `pipeline/rebuild-entities.sh` | Rebuild entity databases from processed transcripts |
