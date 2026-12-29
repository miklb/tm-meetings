# Video Pipeline Plan

Phased plan to consolidate the video matching and offset calculation into a single automated pipeline.

**Status:** All steps complete (1-5).

---

## Completed

### Step 1: Meeting Type Auto-Detection

**File:** `src/meeting_type_detector.py`

Automatically detects meeting type from transcript data so youtube_fetcher.py no longer requires manual `--meeting-type` specification.

**Detection priority:**

1. `meeting_title` field — specific types (CRA, Workshop, Special, Evening) match first
2. First 5 segment texts — catches CRA meetings with generic title
3. `meeting_date_time` field — evening meetings detected by 5:01 P.M. scheduled time
4. `meetings_metadata.json` lookup — fallback for older meetings
5. Default: "City Council"

**Integration points:**

- `youtube_fetcher.py` — `save_video_mapping()` auto-detects when `--meeting-type` is omitted
- `youtube_fetcher.py` CLI — `--transcript` flag for explicit transcript path
- Legacy fallback — older videos using "TCC" abbreviations are retried automatically

**Usage (no change needed for explicit type):**

```bash
# Before: required --meeting-type
python src/youtube_fetcher.py 2025-11-13 --meeting-type CRA

# After: auto-detected from transcript
python src/youtube_fetcher.py 2025-11-13 --meeting-id 2645

# Or with explicit transcript path
python src/youtube_fetcher.py 2025-11-13 --meeting-id 2645 --transcript data/transcripts/transcript_2645_2025-11-13.json
```

### Step 2: Offset Auto-Save

**File:** `scripts/build/match_whisper_to_transcript.py`

After calculating the offset, the script now writes `offset_seconds` directly back into the video mapping JSON file. No more manual JSON editing.

**Behavior:**

- Enabled by default when `--video-mapping` is provided
- Finds the matching `video_id` entry and sets `offset_seconds`
- Disable with `--no-save` flag if you want dry-run behavior
- Prints confirmation: `✅ Saved offset_seconds=552 to video_mapping_2645.json for video SocxtU6vTKc`

**Usage (unchanged, just works now):**

```bash
python scripts/build/match_whisper_to_transcript.py SocxtU6vTKc \
  data/processed/processed_transcript_2645_2025-11-13.json \
  --video-mapping data/video_mapping_2645.json
# → Calculates offset AND saves it to the file
```

### Step 3: Transcript Gap Detection

**File:** `src/transcript_gap_detector.py`

Scans consecutive segment timestamps in the official transcript for pauses ≥ 10 minutes, then picks each video part's boundary from the videos' lengths: the latest pause whose pre-gap segment still fits inside part 1's video (`select_part_boundaries`). A fixed 60-minute threshold missed the 34-minute lunch the 9/17/26 video was split at, while an 11-minute pause the same afternoon was not a split. Populates `transcript_start_time` in the video mapping JSON, used to assign segments to the correct video part when rendering transcripts (the Eleventy site reads segments from data/meetings.db).

**How it works:**

1. Parse each segment's wall-clock timestamp (e.g., `12:02:47PM`) to minutes since midnight
2. Compare consecutive timestamps — every pause ≥ the floor (10 min) is a candidate; the video lengths decide which is a part boundary
3. Map gaps sequentially to Part 2, Part 3, etc.
4. Write `transcript_start_time` (the resume timestamp) into the video mapping

**Verified on real data:** Meeting 2645 correctly detects a 93.8-minute lunch break (12:02:47PM → 1:36:37PM).

**Standalone usage:**

```bash
# Detect gaps and display
python -m src.transcript_gap_detector data/processed/processed_transcript_2645_2025-11-13.json

# Detect gaps and save to video mapping
python -m src.transcript_gap_detector data/processed/processed_transcript_2645_2025-11-13.json \
  --video-mapping data/video_mapping_2645.json

# Dry run (detect only, don't save)
python -m src.transcript_gap_detector data/processed/processed_transcript_2645_2025-11-13.json \
  --video-mapping data/video_mapping_2645.json --dry-run

# Custom floor for candidate pauses (default: 10 minutes)
python -m src.transcript_gap_detector transcript.json --min-gap 20
```

**Integrated usage (via match_whisper_to_transcript.py):**

```bash
python scripts/build/match_whisper_to_transcript.py SocxtU6vTKc \
  data/processed/processed_transcript_2645_2025-11-13.json \
  --video-mapping data/video_mapping_2645.json \
  --detect-gaps
# → Calculates offset, saves it, THEN detects gaps and saves transcript_start_time
```

---

### Step 4: Adaptive Whisper Duration

**File:** `scripts/build/match_whisper_to_transcript.py` — `calculate_smart_duration()`

Dynamically determines the optimal Whisper audio sample length based on part number, chapter data, and meeting start time. Replaces the previous stub that always returned 600s.

**Rules applied:**
| Scenario | Duration | Rationale |
|----------|----------|-----------|
| Part 1, no chapters | 600s (10 min) | Standard |
| Part 1, chapters available | 600s | First chapter is usually at 0:00 |
| Part 2+, chapters show content > 600s | `chapter[1].seconds + 120` | Sample past the intro |
| Part 2+, chapters ≤ 600s | 600s | Fits within default |
| Part 2+, no chapter data | 900s (15 min) | Conservative default |
| Part 2+, only "Start" chapter (len=1) | 900s | Treated as no usable chapter data |
| Evening session (transcript starts ≥ 5 PM) | +120s buffer | Evening intros tend to be longer |

**Meeting start time evaluation:**

The function reads the first segment timestamp from the official transcript to detect evening sessions (≥ 5 PM), which get an additional 120-second buffer on any part. Afternoon meetings (< 5 PM) do not receive the buffer. This handles the pattern where evening sessions have longer countdown graphics before the meeting begins.

**Verified on real data:**

- Meeting 2645 Part 2: chapter at 672s → 792s sample (covers actual 630s intro)
- Meeting 2637 Part 2: chapter at 506s → 600s (fits within default, covers actual 476s intro)

### Step 5: Unified `process_video.py` Command

**File:** `scripts/build/process_video.py`

Single entry point that chains Steps 1-4 into one command per meeting. Handles transcript discovery, meeting type auto-detection, YouTube video fetching, adaptive Whisper transcription, offset matching, and gap detection.

**Usage:**

```bash
# Full pipeline for one meeting
python scripts/build/process_video.py 2645 2025-11-13

# With explicit type override
python scripts/build/process_video.py 2645 2025-11-13 --meeting-type CRA

# Dry run (show what would happen)
python scripts/build/process_video.py 2645 2025-11-13 --dry-run

# Skip YouTube API call (use existing video mapping only)
python scripts/build/process_video.py 2645 2025-11-13 --skip-fetch
```

**Flow:**

1. Locate transcript (processed → raw fallback) and auto-detect meeting type
2. Call YouTube Data API to find videos → save `video_mapping_<ID>.json` (or reuse existing)
3. For each video part:
   a. Calculate Whisper sample duration (adaptive — Step 4)
   b. Transcribe with Whisper (cached in `data/whisper_cache/`)
   c. Match to official transcript → auto-save `offset_seconds`
4. Detect transcript gaps → save `transcript_start_time` for Part 2+ (multi-part only)
5. Print summary with final state of all video entries

**Smart behaviors:**

- Skips videos that already have `offset_seconds` set
- Reuses existing video mapping files (won't re-fetch from YouTube API)
- Uses Whisper cache from previous runs
- Rate-limits yt-dlp downloads (7s delay between consecutive videos)
- Detects evening sessions from transcript start time for longer Whisper samples

**Rate limiting considerations:**

- YouTube Data API: ~102 quota units per meeting (search + video details). Safe for ~90 meetings/day on free tier.
- yt-dlp audio download: one lookup per video, then every sample is cut from the saved answer; 7 seconds between videos. See "Asking YouTube for audio" below.
- Whisper: Local CPU only, no rate limits. `small` model balances speed/accuracy. The weights are pinned to a Hugging Face commit (`PINNED_REVISIONS` in `scripts/build/transcribe_with_whisper.py`), so a run never downloads new weights and, once cached, never calls the hub.
- No `youtube-transcript-api` calls — avoids IP banning entirely.

**Prerequisite:** Transcript must already be scraped and capitalized (WORKFLOW.md steps 1-2).

### Asking YouTube for audio

**File:** `src/youtube_audio.py`

YouTube asked this address to "confirm you're not a bot" on 2026-12-23 and 2026-12-29. Every script that needs audio goes through this module, which:

- uses the yt-dlp in the processor venv, with its PO token plugin, whether or not the venv is activated, and stops if either is missing;
- looks a video up once and saves the answer in `~/.cache/tampa-meetings/youtube/` until its stream addresses expire (a few hours). The opening listen, the late listen and the check all cut their samples from it. They used to make a lookup each;
- treats the bot check, a 429 or "content isn't available, try again later" as a refusal: no retry, exit code 3, and no script asks again for 5 days (`COOLDOWN_DAYS`). A 403 is an ordinary failure and gets a fresh lookup.

Whether this keeps YouTube from asking isn't known yet, so a refusal no longer stops the archive. `process_video.py` places each video without an offset by when its stream started (`estimate_offsets`), marked `offset_source: "stream_start"`, and `archive-meeting.sh` carries on:

| After a refusal | Recorded as | On the site |
| --- | --- | --- |
| Every video placed, audit passes | `skipped`, with a note | Transcript and videos |
| A video that couldn't be placed, or the audit fails | `fail`, with a note | Transcript only |

Archiving the date again after the hold measures the offsets and checks them. Each run lists the dates still waiting.

### Older meetings: choosing videos by stream start time

**Files:** `src/stream_start.py`, `scripts/build/choose_backfill_videos.py`

The title search in Step 2 doesn't fit the 2023-2024 titles ("TCC Pt. 2  6/15/23", "TCCPM 7/20/23", "CRA11/9/23"). In a dry run over May 2023 to July 2025 it got 48 of 137 meetings wrong: the evening council video for the morning CRA meeting, or part 2 ahead of part 1.

YouTube records when each live stream started (`liveStreamingDetails.actualStartTime`, returned only when that part is asked for). That is 0:00 on the video, not the start of the meeting: the filler before the gavel is part of the stream, so it is counted however long it runs. The transcript stamps each line with the time of day. The difference says which video a line is in and roughly where. Don't use `publishedAt` for this; it is hours later.

```bash
# See the choices, then save them
python scripts/build/choose_backfill_videos.py --from 2023-11-01 --to 2023-12-31 --dry-run
python scripts/build/choose_backfill_videos.py --from 2023-11-01 --to 2023-12-31

# Then sync and check each one as usual, from the repo root
pipeline/archive-meeting.sh 2513 2023-11-02 --skip-agenda --skip-site --no-sync
```

- It writes `video_mapping_<ID>.json` with the parts in the order they ran, `stream_started_at` on each, and `transcript_start_time` on part 2 on. It leaves an existing mapping alone.
- It prints `LOOK` for lines no video holds and for videos the City uploaded afterward. Those have no start time, so they are never chosen; add one by hand if it fills a hole.
- `calculate_smart_duration` listens to five minutes around the expected spot, from one minute before it to four after, instead of the first 10 to 25 minutes. Most of those were filler. It goes on longer, up to 15 minutes, until the fourth line is due: the opening line is sometimes stamped minutes before anyone speaks (12/17/26 part 2, by six and a half).
- A stream can lose time partway through (1/23/25 slips about 50 seconds by noon), and only the audio shows that.
- `scripts/audit-video-offsets.py` compares each offset with the start time and flags a difference over 30 seconds, allowing for the usual 9. The archive pipeline then records the meeting as failed and its videos stay off the site until someone looks.
- `scripts/build-db.js` also leaves out a chosen meeting's videos until all of them have an offset.
- `--sync` estimates each offset from the start time, with no audio, when the recording is as long as the stream was live. One that came out short lost time somewhere, or had its end cut off, and is listed as `NEEDS AUDIO`: run `scripts/check-video-drift.py --tid <ID> --part <N> --late-first --window 900 --write` on those, a few a day. An estimate says `offset_source: "stream_start"`, and a Whisper sync replaces it.

### New meetings: what the start time adds

Videos are still found by title, and Whisper still sets the offset. `youtube_fetcher.py` also saves when the stream started and ended, which takes no extra request, and with that:

1. The opening listen is five minutes around the expected spot, not the first 10 to 25. If nobody speaks or nothing matches there, it falls back to the longer window.
2. `archive-meeting.sh` listens to three minutes near the end of each video (`check-video-drift.py --late-first`), picking a stretch where several people start speaking, since one long public comment gives it nothing to match. It also listens once where the transcript changes clocks (below). If the offset still holds, that is all. If not, it finds where it stopped and saves a sync point.
3. The audit compares the offset with the start time, unless step 2 has settled it against the audio.

With the mid-meeting check that is about 11 minutes of audio per video, where the opening alone used to take 10 to 25. Clips are deleted once they are read.

### Links: lead-in and sync points

**Files:** `site/lib/seek-math.js`, `src/sync_points.py`, `scripts/check-video-drift.py`

A link should start just before the person speaks. Measured on 625 lines in 95 synced videos (2026-12-22, opening minutes only), the computed position is within 2 seconds early to 4 late of the first word for nine lines in ten, and 39% started just after it. Links now start `LEAD_IN_SECONDS` (3) sooner: 7% start after the first word and 89% start within 5 seconds before it.

One offset holds for a whole video only if the stream never lost time and the transcript's clock was right throughout. Where it stops holding, the video carries `sync_points`, each a transcript time and the offset to use from then on. `build-db.js` stores them and `seek-math.js` applies them.

About half the transcripts stamp part of a meeting `07:58:51PM` and the rest `7:59:28PM`. Those look like two captioning computers trading off, each with its own clock. On 7/31/25 every line from 7:59:28PM on is 27 seconds off from the lines before it. `clock_changes()` in `src/sync_points.py` finds those lines, so a step there needs no hunting. Hours 10 to 12 look the same on both, so a change in late morning doesn't show.

The chair's opening line is sometimes stamped well before it was said, by six minutes on 12/17/26 part 2. When the words Whisper heard at the start have it, that line gets a sync point of its own and the next line goes back to the video's offset.

`scripts/check-video-drift.py` finds where a sync stops holding. Every place it listens is another download from YouTube, which has refused this address before, so the pipeline runs it with `--late-first`: one listen near the end, one for each change of clocks, and more only when one of those is out. Without the flag it listens at least every 45 minutes along each video.

---

## Data Schema

### video*mapping*<ID>.json (current + planned fields)

```json
{
  "meeting_id": 2645,
  "meeting_date": "2025-11-13",
  "meeting_type": "CRA",
  "videos": [
    {
      "video_id": "SocxtU6vTKc",
      "title": "Community Redevelopment Agency - 11/13/25",
      "part": 1,
      "session": null,
      "published_at": "2025-11-14T05:21:32Z",
      "duration": "PT3H7M21S",
      "offset_seconds": 552,
      "transcript_start_time": null,
      "chapters": [...]
    },
    {
      "video_id": "oCSGYDZXHbk",
      "title": "Community Redevelopment Agency - 11/13/25 - Part 2",
      "part": 2,
      "session": null,
      "published_at": "2025-11-14T09:35:21Z",
      "duration": "PT2H55M48S",
      "offset_seconds": 630,
      "transcript_start_time": "1:36:00PM",
      "chapters": [...]
    }
  ]
}
```

- `offset_seconds` — seconds of dead time (intro/music) before speech starts **in that video**
- `transcript_start_time` — the official transcript timestamp where this video's content begins (Step 3)
- `meeting_type` — canonical label, added by Step 1. Left out of backfilled mappings on purpose: `build-db.js` takes it over the transcript's own title when it matches transcripts to agendas
- `stream_started_at` — when the live stream started, UTC; that moment is 0:00 on the video (absent on uploads and on meetings synced before 2026-12-22)

---

## File Inventory

| File                                           | Status       | Purpose                                              |
| ---------------------------------------------- | ------------ | ---------------------------------------------------- |
| `src/meeting_type_detector.py`                 | ✅ Done      | Meeting type auto-detection                          |
| `src/youtube_fetcher.py`                       | ✅ Updated   | Integrated auto-detection + legacy fallback          |
| `scripts/build/match_whisper_to_transcript.py` | ✅ Updated   | Auto-save offset + gap detection + adaptive duration |
| `tests/test_meeting_type_detector.py`          | ✅ Done      | Tests for detection + offset save                    |
| `tests/test_smart_duration.py`                 | ✅ Done      | Tests for adaptive Whisper duration                  |
| `src/transcript_gap_detector.py`               | ✅ Done      | Transcript gap detection                             |
| `tests/test_transcript_gap_detector.py`        | ✅ Done      | Tests for gap detection + mapping save               |
| `scripts/build/process_video.py`               | ✅ Done      | Unified video pipeline command                       |
| `tests/test_process_video.py`                  | ✅ Done      | Tests for unified pipeline                           |
| `src/stream_start.py`                          | ✅ Done      | Stream start times: choosing videos, checking offsets |
| `scripts/build/choose_backfill_videos.py`      | ✅ Done      | Saves mappings for older meetings                    |
| `tests/test_stream_start.py`                   | ✅ Done      | Tests for both                                       |
| `docs/VIDEO_PIPELINE.md`                       | ✅ This file | Plan and reference                                   |

---

_Last updated: December 22, 2026_
