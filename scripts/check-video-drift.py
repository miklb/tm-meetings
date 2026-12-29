#!/usr/bin/env python3
"""
Check that a meeting's video links stay right to the end, not just at the start.

Listens to short stretches of each video: near the start, near the end, and at
least every 45 minutes between. In each it finds the transcript's lines in what
Whisper hears and measures how far they are from where offset_seconds puts them.
If that changes partway, the stream dropped time or the transcript's clock was
corrected; it listens again between the two samples until it has the spot, and
records a sync point there (see transcript-cleaner/processor/src/sync_points.py).

YouTube has turned this address away before. However many samples it takes, a video
is looked up once, and a refusal ends the run (exit 3; src/youtube_audio.py). The archive pipeline runs this with --late-first: one listen near the end, one
more for each time the captions change computers (sync_points.clock_changes), and
the rest only when one of those is out. Without it, expect five or more per video.

Usage (pipeline venv):
    python3 scripts/check-video-drift.py --tid <TID>           # measure and print
    python3 scripts/check-video-drift.py --tid <TID> --write   # and save sync points
    python3 scripts/check-video-drift.py --tid <TID> --part 2 --late-first --window 900 --write

The last form is also for older videos whose recording came out short
(choose_backfill_videos.py --sync lists them). They have no offset yet, so it
starts from the one their stream's start time gives. It listens near the end, and
only if that is out does it look for where, to within `--window` seconds.

Without --write nothing is changed. Exits 1 when a part could not be measured.
"""
import argparse
import glob
import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from difflib import SequenceMatcher
from statistics import median

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, 'transcript-cleaner', 'processor'))
from src.stream_start import ESTIMATE, expected_offset  # noqa: E402
from src.sync_points import (STEP_SECONDS, STEP_WINDOW_SECONDS, clock_changes, offset_at,  # noqa: E402
                             points_from, since, survey)

_spec = importlib.util.spec_from_file_location(
    'verify_offset', os.path.join(REPO_ROOT, 'scripts', 'verify-offset.py'))
vo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vo)

HEARD_DIR = os.path.join(vo.MAPPING_DIR, 'whisper_cache')  # not in git
PAUSE_SECONDS = 20        # between downloads
HALF_WINDOW = 90          # seconds of audio either side of the spot
WIDE_HALF_WINDOW = 300    # tried once when nothing matches: the video may be minutes out
# How much of a line has to be heard. Checked 2026-12-22 against 1,095 lines whose
# place was known: 24 words at .65 finds 80% of them, 8 words at .85 found 50%
# (Whisper garbles names), and as few land in the wrong place (2%).
LINE_WORDS = 24
MIN_RATIO = 0.65
RUN_WORDS = 7             # or this many in a row, when an opening line's start was missed
LEAD_WORDS = 4            # one of the first few has to be there: that is the moment we want
SECONDS_PER_WORD = 0.35
ENOUGH_LINES = 5          # a stretch with this many is as good as any
SPOT_ROOM_SECONDS = 300   # how far to move from the spot asked for to get them
AGREE_SECONDS = 4         # lines this close to each other back one measurement
MIN_LINES = 2


class DownloadFailed(Exception):
    """YouTube would not give the audio. Stop, rather than keep asking."""


def opening(text):
    """The words of a line to listen for, or None when they could be anywhere
    ("Thank you. Thank you very much.")."""
    target = vo.normalize_words(text)[:LINE_WORDS]
    return target if len(target) >= 7 and len(set(target)) >= 6 else None


def busy_spot(openings, at, room, width):
    """Middle of the stretch, up to `width` seconds long, with the most lines to
    listen for, within `room` seconds of `at`; the nearest one when several have
    enough. A three-minute public comment has one line in it, so the exact spot
    asked for may have nothing to match. None when there is nothing in reach.
    `openings` is sorted."""
    best = None
    for i, first in enumerate(openings):
        group = [t for t in openings[i:] if t - first <= width]
        middle = (group[0] + group[-1]) / 2
        if abs(middle - at) <= room:
            rank = (min(len(group), ENOUGH_LINES), -abs(middle - at))
            if best is None or rank > best[0]:
                best = rank, middle
    return best and best[1]


def line_drifts(lines, words, half_window):
    """For each transcript line, how far its first word is from where it should be.
    `lines` is [(predicted_seconds, text)], `words` [(WORD, seconds)]."""
    out = []
    for index, (predicted, text) in enumerate(lines):
        target = opening(text)
        if target is None:
            continue
        lead = {w: k for k, w in reversed(list(enumerate(target[:LEAD_WORDS])))}
        near = [(w, t) for w, t in words if abs(t - predicted) <= half_window]
        best, heard = 0.0, None
        for i, (word, t) in enumerate(near):
            if word not in lead:
                continue
            k = lead[word]
            said = [w for w, _ in near[max(0, i - k):max(0, i - k) + len(target)]]
            ratio = SequenceMatcher(None, target, said, autojunk=False).ratio()
            if ratio > best:
                best, heard = ratio, t - SECONDS_PER_WORD * k
        if best >= MIN_RATIO:
            out.append((index, heard - predicted))
    return out


def agreed_drift(drifts):
    """The largest group of lines that agree, as (median drift, first index, count), or None."""
    best = []
    for _, d in drifts:
        group = [(i, x) for i, x in drifts if abs(x - d) <= AGREE_SECONDS]
        if len(group) > len(best):
            best = group
    if len(best) < MIN_LINES:
        return None
    return median(x for _, x in best), min(i for i, _ in best), len(best)


def make_measure(video, part_segments, baseline, listen=None, changes=()):
    """measure(at, room) for sync_points.survey. `listen(start, end)` returns the
    words heard in that stretch of video, timed from the start of the video."""
    duration = vo.parse_iso_duration(video.get('duration')) or 0
    timed = [(since(baseline, s['secs']), s) for s in part_segments]
    openings = sorted(t for t, s in timed if opening(s['text']))
    starts = [c['first'] for c in changes]

    def listen_online(start, end):
        from scripts.build.transcribe_with_whisper import download_audio_sample
        start = int(start)
        # What was heard is kept (words and times, not audio), so a run that is
        # stopped or repeated doesn't ask YouTube for the same stretch again.
        kept = os.path.join(HEARD_DIR, f"{video['video_id']}_heard_{start}s_{int(end) - start}s.json")
        if os.path.exists(kept):
            with open(kept) as f:
                return [tuple(w) for w in json.load(f)]
        print(f"  listening at {start // 3600}:{start % 3600 // 60:02d}:{start % 60:02d} "
              f"for {int(end) - start}s", file=sys.stderr, flush=True)
        time.sleep(PAUSE_SECONDS)
        try:
            path = download_audio_sample(video['video_id'], int(end) - start, start)
        except (RuntimeError, subprocess.CalledProcessError) as e:
            raise DownloadFailed(str(e)) from e
        try:
            words = [(w, round(float(t) + start, 2)) for w, t in vo.transcribe(path)]
        finally:
            if os.path.exists(path):
                os.remove(path)
        os.makedirs(HEARD_DIR, exist_ok=True)
        with open(kept, 'w') as f:
            json.dump(words, f)
        return words

    listen = listen or listen_online

    def measure(at, room=SPOT_ROOM_SECONDS):
        # Only lines stamped by the same clock as the one at `at`
        low = max((t for t in starts if t <= at), default=float('-inf'))
        high = min((t for t in starts if t > at), default=float('inf'))
        at = busy_spot([t for t in openings if low <= t < high], at, room, 2 * HALF_WINDOW - 30)
        if at is None:
            return None  # nobody starts a line there that could be recognized
        for half in (HALF_WINDOW, WIDE_HALF_WINDOW):
            centre = video['offset_seconds'] + at
            start, end = max(0, centre - half), centre + half
            if duration:
                end = min(end, duration)
            if end - start < 20:
                return None
            lines = [(video['offset_seconds'] + t, s) for t, s in timed if low <= t < high]
            lines = [(p, s) for p, s in lines if start <= p <= end]
            found = agreed_drift(line_drifts([(p, s['text']) for p, s in lines], listen(start, end), half))
            if found:
                drift, first, count = found
                seg = lines[first][1]
                return {'at': since(baseline, seg['secs']), 'from': seg['ts'],
                        'drift': round(drift, 1), 'lines': count}
        return None

    return measure


def opening_words(video):
    """What Whisper heard at the start when the video was synced, or [] if it wasn't kept."""
    saved = glob.glob(os.path.join(HEARD_DIR, f"{glob.escape(video['video_id'])}_*min.json"))
    saved += glob.glob(os.path.join(HEARD_DIR, f"{glob.escape(video['video_id'])}_*_skip*s_*s.json"))
    words = []
    for path in saved:
        with open(path) as f:
            heard = [(w, x['start']) for s in json.load(f).get('segments') or []
                     for x in s.get('words') or [] for w in vo.normalize_words(x['word'])[:1]]
        words = max(words, heard, key=len)
    return words


def run_drift(predicted, text, words, half_window):
    """How far a line is from where it should be, from its longest run of words
    heard in a row, or None. For one whose start Whisper missed: a microphone
    coming on after the chair has begun."""
    target = opening(text) or []
    near = [(w, t) for w, t in words if abs(t - predicted) <= half_window]
    run = SequenceMatcher(None, target, [w for w, _ in near], autojunk=False).find_longest_match()
    if run.size < RUN_WORDS:
        return None
    return near[run.b][1] - SECONDS_PER_WORD * run.a - predicted


def pin_first_line(points, video, part_segments, baseline, words):
    """The chair's opening line is sometimes stamped well before it was said: 37
    seconds on 7/31/25, six minutes on 12/17/26. When the words from the start
    have it, give that one line its own place and leave the rest alone."""
    if len(part_segments) < 2 or not words:
        return points
    first, second = part_segments[:2]
    rest = offset_at({**video, 'sync_points': points}, baseline, second['secs'])
    gap = since(baseline, second['secs'])
    room = gap + 15  # to hear all of it
    found = line_drifts([(rest, first['text'])], words, room)
    late = found[0][1] if found else run_drift(rest, first['text'], words, room)
    # Said later than its stamp, and before the line after it
    if late is None or not STEP_SECONDS < late <= gap + STEP_SECONDS:
        return points
    return [{'from': first['ts'], 'offset_seconds': int(round(rest + late))},
            {'from': second['ts'], 'offset_seconds': rest}] + [
                p for p in points if p['from'] not in (first['ts'], second['ts'])]


def check_part(mapping, segments, video, listen=None, window=STEP_WINDOW_SECONDS, late_first=False):
    """Samples and sync points for one video, or a reason it couldn't be measured."""
    context = vo.part_context(mapping, segments, video.get('part', 1))
    if context is None or context == 'AMBIGUOUS':
        return None, None, 'part boundaries are not set'
    baseline, part_segments, _ = context
    if not part_segments:
        return None, None, 'no transcript lines in it'
    if video.get('offset_seconds') is None:
        estimate = expected_offset(video, mapping['meeting_date'], part_segments[0]['ts'])
        if estimate is None:
            return None, None, 'not synced yet'
        video['offset_seconds'], video['offset_source'] = int(round(estimate)), ESTIMATE
    duration = vo.parse_iso_duration(video.get('duration')) or 0
    length = max(since(baseline, s['secs']) for s in part_segments)
    if duration:
        length = min(length, max(0, duration - video['offset_seconds']))
    changes = [c for c in clock_changes([s['ts'] for s in part_segments],
                                        [since(baseline, s['secs']) for s in part_segments])
               if c['first'] < length]
    samples = survey(make_measure(video, part_segments, baseline, listen, changes),
                     length, window, late_first, changes)
    if not samples:
        return None, None, 'no lines matched the audio'
    points = points_from(samples, video['offset_seconds'], part_segments[0]['ts'], changes)
    return samples, pin_first_line(points, video, part_segments, baseline, opening_words(video)), None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tid', type=int, required=True)
    ap.add_argument('--write', action='store_true', help='save sync points in the mapping file')
    ap.add_argument('--part', type=int, default=None, help='one video only (default: every part)')
    ap.add_argument('--late-first', action='store_true',
                    help='listen near the end, and stop there if the offset still holds')
    ap.add_argument('--window', type=int, default=STEP_WINDOW_SECONDS,
                    help='how closely to place a slip, in seconds (default: %(default)s)')
    args = ap.parse_args()

    path = os.path.join(vo.MAPPING_DIR, f'video_mapping_{args.tid}.json')
    mapping = vo.load_mapping(args.tid)
    segments = vo.load_segments(args.tid) or []
    missed = 0
    for video in sorted(mapping.get('videos', []), key=lambda v: v.get('part', 1)):
        if args.part is not None and video.get('part', 1) != args.part:
            continue
        had = video.get('offset_seconds')
        try:
            samples, points, reason = check_part(mapping, segments, video, window=args.window,
                                                 late_first=args.late_first)
        except DownloadFailed as e:
            print(f'stopping: YouTube would not give the audio ({e})')
            return 3
        name = f"{mapping.get('meeting_date')} {args.tid} part {video.get('part', 1)}"
        if reason:
            missed += 1
            if had is None:  # nothing was heard to back the starting point
                video.pop('offset_seconds', None)
                video.pop('offset_source', None)
            print(f'{name}: not measured, {reason}')
            continue
        print(f'{name}: ' + ', '.join(f"{s['from']} {s['drift']:+.0f}s" for s in samples))
        for p in points:
            print(f"    from {p['from']} use {p['offset_seconds']}s "
                  f"({p['offset_seconds'] - video['offset_seconds']:+.0f}s)")
        if args.write:
            video.pop('sync_points', None)
            if points:
                video['sync_points'] = points
            video['drift_check'] = {
                'checked_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
                'samples': [{'at': s['from'], 'off_by': s['drift'], 'lines': s['lines']} for s in samples],
            }
    if args.write:
        with open(path, 'w') as f:
            f.write(json.dumps(mapping, indent=2) + '\n')
    return 1 if missed else 0


if __name__ == '__main__':
    sys.exit(main())
