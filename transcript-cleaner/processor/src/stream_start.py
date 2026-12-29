"""
Stream start times: a second measure of where a video falls in a meeting.

YouTube records the moment each live stream started
(liveStreamingDetails.actualStartTime). That moment is 0:00 on the video. It is
not when the meeting started: the filler before the gavel is part of the stream,
so however long it runs, it is counted. The City's transcript stamps every line
with the time of day it was said. Subtracting one from the other says which video
a line is in and roughly how far into it.

Used three ways, all only for videos that carry `stream_started_at`:

  1. scripts/build/choose_backfill_videos.py picks the videos of an older meeting
     by the hours they cover. The older titles can't be relied on for that
     ("TCC Pt. 2  6/15/23", "TCCPM 7/20/23", "CRA11/9/23").
  2. scripts/audit-video-offsets.py compares it with the offset Whisper measured
     and flags the meeting when they disagree.
  3. choose_backfill_videos.py --sync sets an offset from it, with no audio, when
     the recording is as long as the stream was live. Those are marked
     `offset_source: "stream_start"`: an estimate, which a Whisper sync replaces.

A recording that came out short lost time somewhere (1/23/25 is 47 seconds short
and slips about that much by noon), and only the audio shows where. Those, and
videos the City uploaded afterward with no start time, are left for Whisper.
"""

import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

CITY_TZ = ZoneInfo("America/New_York")

# Speech is heard about this long after stream start + transcript time says it
# should be: the median over the 138 synced live streams on 2026-12-22.
TYPICAL_LAG_SECONDS = 9
# Further apart than this and a person should look. 135 of those 138 are closer.
MAX_DISAGREEMENT_SECONDS = 30

# Recordings usually run this much longer than the stream was live (median of 445
# council streams, 2026-12-22). One further from that than the limit lost time,
# or its end was cut off. A link into it can be out by as much as it lost, so the
# limit is inside MAX_DISAGREEMENT_SECONDS.
TYPICAL_EXTRA_SECONDS = 11
MAX_LOST_SECONDS = 25
ESTIMATE = "stream_start"

# A line may be stamped a little outside the stream it was said in.
EARLY_SLACK_SECONDS = 15
LATE_SLACK_SECONDS = 30
# Fewer lines than this is a stray stamp or a handover, not a video of the meeting.
MIN_LINES = 3

_COUNCIL_TITLE_RE = re.compile(r"TCC|CRA|[Cc]ouncil|COUNCIL|[Rr]edevelopment|[Bb]udget|[Ww]orkshop|WORKSHOP")
_DURATION_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def is_council_title(title: str) -> bool:
    """True for council and CRA videos; the channel also carries the City's boards."""
    return bool(_COUNCIL_TITLE_RE.search(title or ""))


def duration_seconds(iso_duration: Optional[str]) -> int:
    """'PT3H1M45S' to seconds; 0 when missing (a stream that has not run yet is 'P0D')."""
    m = _DURATION_RE.match(iso_duration or "")
    if not m:
        return 0
    d, h, mn, s = (int(g) if g else 0 for g in m.groups())
    return d * 86400 + h * 3600 + mn * 60 + s


def local_start(stream_started_at: str) -> datetime:
    """YouTube's UTC start time as Tampa wall-clock time (naive, like the transcript's)."""
    started = datetime.fromisoformat(stream_started_at.replace("Z", "+00:00"))
    return started.astimezone(CITY_TZ).replace(tzinfo=None)


def seconds_into_stream(stream_started_at: str, meeting_date: str, timestamp: str) -> Optional[float]:
    """
    Seconds from the start of the stream to a transcript timestamp.

    Negative when the line was said before the stream started. A time more than
    twelve hours before the start belongs to the next morning (evening sessions
    can run past midnight). None when the timestamp can't be read.
    """
    text = re.sub(r"\s+", "", (timestamp or "").upper())
    for fmt in ("%I:%M:%S%p", "%I:%M%p"):
        try:
            clock = datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    day = datetime.strptime(meeting_date, "%Y-%m-%d")
    said = day.replace(hour=clock.hour, minute=clock.minute, second=clock.second)
    elapsed = (said - local_start(stream_started_at)).total_seconds()
    if elapsed < -12 * 3600:
        elapsed += timedelta(days=1).total_seconds()
    return elapsed


def expected_offset(video: dict, meeting_date: str, baseline_timestamp: str) -> Optional[float]:
    """
    Where the stream's start time puts the video's first transcript line, in
    seconds into the video. Comparable to `offset_seconds`. None without a
    recorded start time.
    """
    started = video.get("stream_started_at")
    if not started or not baseline_timestamp:
        return None
    elapsed = seconds_into_stream(started, meeting_date, baseline_timestamp)
    return None if elapsed is None else elapsed + TYPICAL_LAG_SECONDS


def disagreement(video: dict, meeting_date: str, baseline_timestamp: str) -> Optional[float]:
    """
    Measured offset minus the one the start time predicts, in seconds. None when
    either is missing. Beyond ±MAX_DISAGREEMENT_SECONDS someone should look.
    """
    expected = expected_offset(video, meeting_date, baseline_timestamp)
    measured = video.get("offset_seconds")
    if expected is None or measured is None:
        return None
    return measured - expected


def lost_seconds(upload: dict) -> Optional[float]:
    """Seconds of the stream missing from its recording. None when YouTube has no
    end time for it."""
    started, ended = upload.get("stream_started_at"), upload.get("stream_ended_at")
    recorded = duration_seconds(upload.get("duration"))
    if not started or not ended or not recorded:
        return None
    live = (local_start(ended) - local_start(started)).total_seconds()
    return live + TYPICAL_EXTRA_SECONDS - recorded


def estimate_offsets(mapping: dict, first_timestamp: str) -> list[str]:
    """
    Set offset_seconds from the start time on each video that has none and lost
    no time. Changes the mapping in place; returns why any were left, one line each.
    """
    left = []
    for video in mapping["videos"]:
        if video.get("offset_seconds") is not None:
            continue
        name = f"part {video.get('part', 1)}, {video['title'].strip()}"
        lost = lost_seconds(video)
        if lost is None:
            left.append(f"{name}: no end time to compare its length with")
        elif abs(lost) > MAX_LOST_SECONDS:
            left.append(f"{name}: recording is {abs(lost):.0f}s {'short' if lost > 0 else 'long'}")
        else:
            expected = expected_offset(
                video, mapping["meeting_date"], video.get("transcript_start_time") or first_timestamp)
            if expected is None:
                left.append(f"{name}: first line has no time")
                continue
            video["offset_seconds"] = int(round(expected))
            video["offset_source"] = ESTIMATE
    return left


def choose_videos(timestamps: list[str], meeting_date: str, uploads: list[dict]) -> dict:
    """
    Pick the live streams that cover a transcript, in the order they ran.

    Args:
        timestamps: every line's timestamp, in transcript order.
        meeting_date: YYYY-MM-DD.
        uploads: channel videos, each with video_id, title, duration and
            stream_started_at (None for one uploaded afterward).

    Returns dict with:
        videos    chosen uploads, copied, with `part` and `lines`, and for part 2
                  on `transcript_start_time` (the first line said in that video)
        uncovered runs of lines no chosen video holds: {first, last, lines}
        overlap   lines that fall inside more than one chosen video
        uploaded  that day's council videos with no start time, for a person to
                  look at; their titles are the only thing tying them to the date
    """
    day = datetime.strptime(meeting_date, "%Y-%m-%d").date()
    council = [u for u in uploads if is_council_title(u.get("title"))]
    streams = sorted(
        (u for u in council
         if u.get("stream_started_at") and duration_seconds(u.get("duration"))
         and local_start(u["stream_started_at"]).date() == day),
        key=lambda u: u["stream_started_at"],
    )

    def inside(stream: dict, timestamp: str) -> bool:
        at = seconds_into_stream(stream["stream_started_at"], meeting_date, timestamp)
        return (at is not None
                and -EARLY_SLACK_SECONDS <= at <= duration_seconds(stream["duration"]) + LATE_SLACK_SECONDS)

    streams = [s for s in streams if sum(inside(s, t) for t in timestamps) >= MIN_LINES]

    lines = [0] * len(streams)
    first_line: list[Optional[str]] = [None] * len(streams)
    uncovered: list[dict] = []
    overlap = 0
    run_open = False
    for ts in timestamps:
        holders = [i for i, s in enumerate(streams) if inside(s, ts)]
        if holders:
            run_open = False
            i = holders[0]
            lines[i] += 1
            first_line[i] = first_line[i] or ts
            overlap += len(holders) > 1
        elif run_open:
            uncovered[-1]["last"] = ts
            uncovered[-1]["lines"] += 1
        else:
            uncovered.append({"first": ts, "last": ts, "lines": 1})
            run_open = True

    videos = []
    for i, stream in enumerate(streams):
        if not lines[i]:
            continue  # another stream already holds every line of it
        video = {**stream, "part": len(videos) + 1, "lines": lines[i]}
        if videos:
            video["transcript_start_time"] = first_line[i]
        videos.append(video)

    return {
        "videos": videos,
        "uncovered": uncovered,
        "overlap": overlap,
        "uploaded": [u for u in council
                     if not u.get("stream_started_at") and _title_has_date(u["title"], day)],
    }


def _title_has_date(title: str, day) -> bool:
    for m, d, y in re.findall(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", title):
        if (int(m), int(d), int(y) % 100) == (day.month, day.day, day.year % 100):
            return True
    return False
