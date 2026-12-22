#!/usr/bin/env python3
"""
Choose the YouTube videos of older meetings by when they were streamed.

For every processed transcript in a date range that has no video mapping yet,
finds the live streams whose hours cover it and writes video_mapping_<ID>.json
with the parts in the order they ran. New meetings don't use this: they go
through src/youtube_fetcher.py, by title, as before.

No audio is downloaded. With --sync it also estimates each video's offset from the
start time, unless the recording is shorter than the stream was live: that one
lost time somewhere, and needs scripts/build/process_video.py, which also replaces
an estimate with a Whisper offset. Until every video of a meeting has an offset,
scripts/build-db.js keeps the meeting's videos off the site.

Reads the channel's upload list once per run (about 2 API units per 50 videos,
against 100 for a single search).

Usage:
    python scripts/build/choose_backfill_videos.py --from 2023-11-01 --to 2023-12-31 --dry-run
    python scripts/build/choose_backfill_videos.py --from 2023-11-01 --to 2023-12-31
    python scripts/build/choose_backfill_videos.py --from 2023-11-01 --to 2023-12-31 --sync
"""

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
DATA_DIR = PROJECT_ROOT / "data"

from src.stream_start import choose_videos, estimate_offsets
from src.youtube_fetcher import YouTubeFetcher

TRANSCRIPT_RE = re.compile(r"^processed_transcript_(\d+)_(\d{4}-\d{2}-\d{2})\.json$")
# A stream can be posted some days before or after it runs
LISTING_MARGIN_DAYS = 14


def list_uploads(fetcher: YouTubeFetcher, oldest: str) -> list[dict]:
    """The channel's videos posted since `oldest` (YYYY-MM-DD), newest first."""
    yt = fetcher.youtube
    channel = yt.channels().list(part="contentDetails", id=fetcher.CHANNEL_ID).execute()
    playlist = channel["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    uploads, token = [], None
    while True:
        page = yt.playlistItems().list(
            part="contentDetails", playlistId=playlist, maxResults=50, pageToken=token).execute()
        ids = [i["contentDetails"]["videoId"] for i in page["items"]]
        details = yt.videos().list(
            part="contentDetails,snippet,liveStreamingDetails", id=",".join(ids)).execute()
        for v in details["items"]:
            snippet = v["snippet"]
            uploads.append({
                "video_id": v["id"],
                "title": snippet["title"],
                "session": fetcher._parse_video_title(snippet["title"])["session"],
                "published_at": snippet["publishedAt"],
                "duration": v["contentDetails"].get("duration"),
                "stream_started_at": v.get("liveStreamingDetails", {}).get("actualStartTime"),
                "stream_ended_at": v.get("liveStreamingDetails", {}).get("actualEndTime"),
                "chapters": fetcher._parse_chapters_from_description(snippet.get("description", "")),
            })
        token = page.get("nextPageToken")
        posted = [i["contentDetails"].get("videoPublishedAt", "") for i in page["items"]]
        if not token or (posted and posted[-1] and posted[-1][:10] < oldest):
            return uploads


def build_mapping(meeting_id: int, meeting_date: str, videos: list[dict]) -> dict:
    """The mapping file for a choice. No meeting_type: build-db.js would take it
    over the transcript's own title when it matches transcripts to agendas."""
    fields = ("video_id", "title", "part", "session", "published_at", "duration",
              "stream_started_at", "stream_ended_at", "transcript_start_time", "chapters")
    return {
        "meeting_id": meeting_id,
        "meeting_date": meeting_date,
        "videos": [{k: v[k] for k in fields if k in v} for v in videos],
    }


def describe(choice: dict) -> list[str]:
    """What a person needs to look at, one line each; empty when nothing."""
    notes = []
    if not choice["videos"]:
        notes.append("no live stream covers this transcript")
    for run in choice["uncovered"] if choice["videos"] else []:
        notes.append(f"no video for {run['lines']} line(s), {run['first']} to {run['last']}")
    if choice["overlap"]:
        notes.append(f"{choice['overlap']} line(s) fall in two videos")
    for u in choice["uploaded"]:
        notes.append(f"uploaded afterward, no start time: {u['title'].strip()} ({u['duration']}, {u['video_id']})")
    return notes


def choose_range(start: str, end: str, uploads: list[dict], data_dir: Path = DATA_DIR,
                 dry_run: bool = False) -> dict:
    """Choose and save for every transcript in the range. Returns counts."""
    counts = {"saved": 0, "already": 0, "none": 0, "look": 0}
    files = []
    for path in (data_dir / "processed").glob("processed_transcript_*.json"):
        m = TRANSCRIPT_RE.match(path.name)
        if m and start <= m.group(2) <= end:
            files.append((m.group(2), int(m.group(1)), path))
    for day, meeting_id, path in sorted(files):
        out = data_dir / f"video_mapping_{meeting_id}.json"
        if out.exists():
            counts["already"] += 1
            print(f"{day}  {meeting_id}  already has a mapping")
            continue
        segments = json.loads(path.read_text()).get("segments", [])
        choice = choose_videos([s["timestamp"] for s in segments if s.get("timestamp")], day, uploads)
        notes = describe(choice)
        titles = "; ".join(f"{v['title'].strip()} ({v['lines']} lines)" for v in choice["videos"])
        print(f"{day}  {meeting_id}  {titles or '-'}")
        for note in notes:
            print(f"    LOOK: {note}")
        counts["look"] += bool(notes)
        if not choice["videos"]:
            counts["none"] += 1
            continue
        if not dry_run:
            out.write_text(json.dumps(build_mapping(meeting_id, day, choice["videos"]), indent=2) + "\n")
        counts["saved"] += 1
    return counts


def sync_range(start: str, end: str, uploads: list[dict], data_dir: Path = DATA_DIR) -> dict:
    """Estimate offsets for the range's chosen videos that have none. Returns counts."""
    counts = {"synced": 0, "left": 0, "meetings_ready": 0, "meetings_waiting": 0}
    ended = {u["video_id"]: u.get("stream_ended_at") for u in uploads}
    files = []
    for path in (data_dir / "processed").glob("processed_transcript_*.json"):
        m = TRANSCRIPT_RE.match(path.name)
        if m and start <= m.group(2) <= end:
            files.append((m.group(2), int(m.group(1)), path))
    for day, meeting_id, path in sorted(files):
        out = data_dir / f"video_mapping_{meeting_id}.json"
        if not out.exists():
            continue
        mapping = json.loads(out.read_text())
        waiting = [v for v in mapping.get("videos", []) if v.get("offset_seconds") is None]
        if not all(v.get("stream_started_at") for v in mapping.get("videos", [])):
            continue  # found by title, not chosen here
        for v in waiting:
            v.setdefault("stream_ended_at", ended.get(v["video_id"]))
        segments = json.loads(path.read_text()).get("segments", [])
        left = estimate_offsets(mapping, segments[0].get("timestamp") if segments else "")
        for note in left:
            print(f"{day}  {meeting_id}  NEEDS AUDIO: {note}")
        counts["synced"] += len(waiting) - len(left)
        counts["left"] += len(left)
        counts["meetings_waiting" if left else "meetings_ready"] += 1
        if waiting:
            out.write_text(json.dumps(mapping, indent=2) + "\n")
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="start", required=True, help="first meeting date, YYYY-MM-DD")
    ap.add_argument("--to", dest="end", required=True, help="last meeting date, YYYY-MM-DD")
    ap.add_argument("--dry-run", action="store_true", help="show the choices without saving them")
    ap.add_argument("--sync", action="store_true", help="also estimate offsets from the start times")
    args = ap.parse_args()

    fetcher = YouTubeFetcher()
    if fetcher.youtube is None:
        print("YOUTUBE_API_KEY is not set", file=sys.stderr)
        return 1
    oldest = (date.fromisoformat(args.start) - timedelta(days=LISTING_MARGIN_DAYS)).isoformat()
    uploads = list_uploads(fetcher, oldest)
    counts = choose_range(args.start, args.end, uploads, dry_run=args.dry_run)
    verb = "would save" if args.dry_run else "saved"
    print(f"\n{verb} {counts['saved']}, already had one {counts['already']}, "
          f"no video {counts['none']}, to look at {counts['look']}")
    if args.sync and not args.dry_run:
        print()
        counts = sync_range(args.start, args.end, uploads)
        print(f"\nestimated {counts['synced']} videos, {counts['left']} need audio; "
              f"meetings ready {counts['meetings_ready']}, waiting {counts['meetings_waiting']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
