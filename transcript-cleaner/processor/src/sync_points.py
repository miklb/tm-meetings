"""
Sync points: where a video slips against the transcript partway through.

`offset_seconds` says where a video's first transcript line is. It holds for the
whole video only if the stream never lost time. Some did: 1/23/25 is right at
9:17 AM and about 50 seconds out by noon, in two steps. The transcript's clock can
be corrected during a meeting too. For those a video carries

    "sync_points": [{"from": "11:12:40AM", "offset_seconds": 505}, ...]

From that transcript time on, use that offset instead. It means what
`offset_seconds` means: position = offset + (line's time - the part's first line's
time). scripts/check-video-drift.py measures and writes them;
site/lib/seek-math.js applies them to the links.
"""

import re
from statistics import median
from typing import Callable, Optional

# Lines wander a couple of seconds either way on their own. A change this big,
# measured over several lines, is the video or the clock moving.
STEP_SECONDS = 4
# How closely a step is pinned down, in transcript seconds
STEP_WINDOW_SECONDS = 150
MAX_SPACING_SECONDS = 45 * 60
MAX_SAMPLES = 24

_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})\s*([AP])M$")


def clock_seconds(timestamp: str) -> Optional[int]:
    """'11:12:40AM' to seconds since midnight, or None."""
    m = _CLOCK_RE.match((timestamp or "").strip().upper())
    if not m:
        return None
    hour = int(m.group(1)) % 12 + (12 if m.group(4) == "P" else 0)
    return hour * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def since(baseline: float, seconds: float) -> float:
    """Seconds after the baseline, wrapping past midnight."""
    elapsed = seconds - baseline
    return elapsed + 86400 if elapsed < -43200 else elapsed


def offset_at(video: dict, baseline: float, seconds: float) -> float:
    """The offset in force for a line said at `seconds` (since midnight)."""
    offset = video.get("offset_seconds") or 0
    at = since(baseline, seconds)
    for point in video.get("sync_points") or []:
        start = clock_seconds(point.get("from"))
        if start is not None and at >= since(baseline, start):
            offset = point["offset_seconds"]
    return offset


def sample_times(length: float) -> list[float]:
    """Where to listen in a part this many seconds long: near the start, near the
    end, and at least every 45 minutes between."""
    first, last = min(90.0, length / 2), max(length - 90.0, length / 2)
    if last - first < 300:
        return [length / 2]
    steps = max(2, -int(-(last - first) // MAX_SPACING_SECONDS))
    return [first + (last - first) * i / steps for i in range(steps + 1)]


def survey(measure: Callable[..., Optional[dict]], length: float,
           window: float = STEP_WINDOW_SECONDS, late_first: bool = False) -> list[dict]:
    """
    Measure across the part, then close in on every step between two samples.

    `measure(at)` listens around `at` seconds after the part's first line and
    returns {"at", "from", "drift", "lines"} for what it heard there, or None. It
    may move to a better spot nearby; `measure(at, room)` limits how far, so that
    a spot between two samples stays between them.

    `window` is how closely to place a step. With `late_first` it listens near the
    end before anything else, and stops there if the offset still holds.
    """
    samples: list[dict] = []
    tried: list[float] = []

    def take(at: float, *room: float) -> bool:
        tried.append(at)
        got = measure(at, *room)
        if got is None or any(abs(got["at"] - s["at"]) < 1 for s in samples):
            return False
        samples.append(got)
        samples.sort(key=lambda s: s["at"])
        return True

    times = sample_times(length)
    if late_first:
        # Nothing may match in the last minutes (votes, a recess): step back
        if not any(take(max(times[-1] - back, length / 2)) for back in (0, 600, 1500)):
            return []
        if abs(samples[0]["drift"]) <= STEP_SECONDS:
            return samples
        times = [times[0]] if len(times) > 1 else []
    for at in times:
        take(at)
    while len(tried) < MAX_SAMPLES:
        for a, b in zip(samples, samples[1:]):
            middle = (a["at"] + b["at"]) / 2
            if (abs(b["drift"] - a["drift"]) > STEP_SECONDS
                    and b["at"] - a["at"] > window
                    and not any(abs(middle - t) < 30 for t in tried)):
                take(middle, (b["at"] - a["at"]) / 4)
                break
        else:
            break
    return samples


def points_from(samples: list[dict], offset_seconds: float, first_line: str) -> list[dict]:
    """
    Turn samples into sync points. None are needed while the drift stays within
    STEP_SECONDS of zero. When the first sample is already out, the opening
    offset itself is, so its point starts at the part's first line.
    """
    points: list[dict] = []
    level: list[float] = [0.0]
    for i, s in enumerate(samples):
        if abs(s["drift"] - median(level)) <= STEP_SECONDS:
            if level == [0.0] and not points:
                continue  # still on the measured offset
            level.append(s["drift"])
            points[-1]["offset_seconds"] = int(round(offset_seconds + median(level)))
            continue
        level = [s["drift"]]
        points.append({"from": first_line if i == 0 else s["from"],
                       "offset_seconds": int(round(offset_seconds + s["drift"]))})
    return points
