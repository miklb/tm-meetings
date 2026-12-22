"""Late check: does an offset still hold at the end of the video, and where does it stop?

Speech is synthetic: one distinct sentence every 20 seconds, heard at its
transcript time plus the offset, less whatever the stream has dropped by then.
"""
import importlib.util
import json
import random
from pathlib import Path

from scripts.build.match_whisper_to_transcript import save_offset_to_mapping
from src.sync_points import clock_changes, clock_seconds, offset_at, points_from, sample_times, survey

REPO_ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("check_video_drift", REPO_ROOT / "scripts" / "check-video-drift.py")
drift = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drift)

OFFSET = 537
START = 9 * 3600 + 7 * 60
WORDS = ("stormwater riverwalk zoning budget ordinance bayshore drainage library transit housing "
         "sidewalk contract appeal variance overlay permit firehouse parking landmark easement "
         "resolution pension airport cemetery festival bridge seawall canopy tunnel streetcar").split()


def stamp(secs):
    secs %= 86400
    h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
    return f"{(h - 1) % 12 + 1}:{m:02d}:{s:02d}{'AM' if h < 12 else 'PM'}"


def sentence(n):
    return " ".join(random.Random(n).sample(WORDS, 10))


def meeting(length, lost):
    """Transcript lines and a listen() for a video that has lost lost(t) seconds by t."""
    segments = [{"ts": stamp(START + t), "secs": (START + t) % 86400, "text": sentence(t // 20), "speaker": "A"}
                for t in range(0, length, 20)]
    words = []
    for t in range(0, length, 20):
        for k, w in enumerate(sentence(t // 20).upper().split()):
            words.append((w, OFFSET + t - lost(t) + 0.4 * k))
    calls = []

    def listen(start, end):
        calls.append((start, end))
        return [(w, t) for w, t in words if start <= t <= end]

    video = {"video_id": "v", "part": 1, "duration": "PT9H", "offset_seconds": OFFSET}
    return {"meeting_id": 1, "videos": [video]}, segments, video, listen, calls


def test_a_repeated_run_does_not_download_the_same_stretch_again(monkeypatch, tmp_path):
    import scripts.build.transcribe_with_whisper as tw
    mapping, segments, video, listen, _ = meeting(3600, lambda t: 0)
    downloads = []

    def download(video_id, duration, start):
        downloads.append((start, duration))
        clip = tmp_path / "clip.mp3"
        clip.write_text(f"{start} {duration}")
        return str(clip)

    def transcribe(path):
        start, duration = map(int, Path(path).read_text().split())
        return [(w, at - start) for w, at in listen(start, start + duration)]

    monkeypatch.setattr(tw, "download_audio_sample", download)
    monkeypatch.setattr(drift.vo, "transcribe", transcribe)
    monkeypatch.setattr(drift.time, "sleep", lambda s: None)
    monkeypatch.setattr(drift, "HEARD_DIR", str(tmp_path / "heard"))
    first = drift.check_part(mapping, segments, video, late_first=True)
    again = drift.check_part(mapping, segments, video, late_first=True)
    assert first == again and first[1] == [] and len(downloads) == 1
    assert not (tmp_path / "clip.mp3").exists()


def test_late_first_stops_after_one_listen_when_the_end_holds():
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0)
    samples, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert len(calls) == len(samples) == 1 and points == []
    assert samples[0]["at"] > 3 * 3600 - 300


def test_late_first_steps_back_from_a_silent_end_and_never_settles_for_the_opening():
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0)
    quiet_after = OFFSET + 3 * 3600 - 700
    samples, _, _ = drift.check_part(mapping, segments, video, late_first=True,
                                     listen=lambda a, b: [w for w in listen(a, b) if w[1] < quiet_after])
    assert len(samples) == 1 and samples[0]["at"] > 3 * 3600 - 1000
    only_opening = lambda a, b: [w for w in listen(a, b) if w[1] < OFFSET + 1200]
    assert drift.check_part(mapping, segments, video, only_opening, late_first=True)[2] == "no lines matched the audio"


def test_late_first_looks_for_the_slip_when_the_end_is_out():
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0 if t < 7000 else 47)
    _, points, _ = drift.check_part(mapping, segments, video, listen, window=900, late_first=True)
    assert [p["offset_seconds"] for p in points] == [OFFSET - 47]
    assert 0 <= clock_seconds(points[0]["from"]) - START - 7000 <= 900
    assert len(calls) <= 6


def test_it_moves_off_a_long_public_comment():
    """12/17/26 part 1: the minutes asked for held one speaker, so nothing could match."""
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0)
    end = 3 * 3600
    segments = [s for s in segments if not end - 280 < s["secs"] - START < end - 20]
    samples, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert len(calls) == 1 and points == [] and samples[0]["lines"] >= drift.ENOUGH_LINES
    assert samples[0]["at"] > end - 500


def test_it_does_not_listen_where_no_line_starts():
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0)
    segments = [s for s in segments if s["secs"] - START < 3 * 3600 - 700] + segments[-1:]
    segments[-1]["text"] = "Thank you."
    samples, _, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert len(calls) == len(samples) == 1


def test_busy_spot():
    assert drift.busy_spot([], 1000, 300, 150) is None
    assert drift.busy_spot([100], 1000, 300, 150) is None
    assert drift.busy_spot([800, 990, 1000, 1010], 900, 300, 150) == 1000
    enough = [700, 710, 720, 730, 740, 1000, 1010, 1020, 1030, 1040, 1050]
    assert drift.busy_spot(enough, 1025, 400, 150) == 1025  # nearest of those with enough


def test_a_line_is_found_with_its_names_garbled():
    text = "Yes. I am roxie lackman. Roxie lackman, speaking as a City of Tampa resident and member of the board"
    said = "YES I M ROXY LACHMAN ROXY LACHMAN SPEAKING AS A CITY OF TAMPA RESIDENT AND MEMBER OF THE BOARD".split()
    words = [(w, 500 + 0.35 * i) for i, w in enumerate(said)]
    assert drift.line_drifts([(501.0, text)], words, 90) == [(0, -1.0)]
    # its opening words cut off: placed from the first one that was heard
    (_, late), = drift.line_drifts([(501.0, text)], words[1:], 90)
    assert abs(late + 1.0) < 0.01


def test_a_short_video_starts_from_its_stream_time():
    mapping, segments, video, listen, _ = meeting(3600, lambda t: 0)
    mapping["meeting_date"] = "2025-01-23"
    del video["offset_seconds"]
    video["stream_started_at"] = "2025-01-23T13:58:12Z"  # 8:58:12; first line 9:07:00
    _, points, reason = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert reason is None and points == []
    assert (video["offset_seconds"], video["offset_source"]) == (OFFSET, "stream_start")


def test_a_steady_video_needs_no_sync_point():
    mapping, segments, video, listen, calls = meeting(3 * 3600, lambda t: 0)
    samples, points, reason = drift.check_part(mapping, segments, video, listen)
    assert reason is None and points == []
    assert samples[0]["at"] < 300 and samples[-1]["at"] > 3 * 3600 - 300
    assert len(calls) == len(samples) == 5  # nothing to close in on


def two_clocks(length, change, lost):
    """7/31/25: stamps lose their leading zero at the line where the other clock takes over."""
    mapping, segments, video, listen, calls = meeting(length, lost)
    for s in segments:
        if s["secs"] - START < change and len(s["ts"]) == 9:
            s["ts"] = "0" + s["ts"]
    return mapping, segments, video, listen, calls


def test_a_change_of_clocks_is_read_from_the_stamps():
    stamps = ["07:58:51PM", "7:59:28PM", "10:05:00PM", "12:10:00AM", "01:00:00AM"]
    assert clock_changes(stamps, [0, 37, 7569, 15069, 18069]) == [
        {"last": 0, "first": 37, "from": "7:59:28PM"}, {"last": 37, "first": 18069, "from": "01:00:00AM"}]
    assert clock_changes(["9:59:00AM", "10:00:00AM", "1:30:00PM"], [0, 60, 12660]) == []


def test_two_clocks_that_agree_cost_one_more_listen():
    mapping, segments, video, listen, calls = two_clocks(3000, 2000, lambda t: 0)
    samples, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert len(calls) == len(samples) == 2 and points == []


def test_a_step_between_two_clocks_starts_at_the_line_where_they_change():
    mapping, segments, video, listen, calls = two_clocks(3000, 2000, lambda t: 0 if t < 2000 else 27)
    _, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert points == [{"from": stamp(START + 2000), "offset_seconds": OFFSET - 27}]
    assert len(calls) == 4  # the end, both sides of the change, and the opening


def test_a_clock_that_is_only_out_in_the_middle_is_caught():
    """Its own stretch is checked even when the end of the video is right."""
    mapping, segments, video, listen, _ = meeting(3200, lambda t: 30 if 900 <= t < 2100 else 0)
    for s in segments:
        if 900 <= s["secs"] - START < 2100:
            s["ts"] = "0" + s["ts"]
    _, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert points == [{"from": "0" + stamp(START + 900), "offset_seconds": OFFSET - 30},
                      {"from": stamp(START + 2100), "offset_seconds": OFFSET}]


def test_a_drop_away_from_the_change_of_clocks_is_still_found():
    mapping, segments, video, listen, _ = two_clocks(3000, 600, lambda t: 0 if t < 2000 else 40)
    _, points, _ = drift.check_part(mapping, segments, video, listen, late_first=True)
    assert [p["offset_seconds"] for p in points] == [OFFSET - 40]
    assert 0 <= clock_seconds(points[0]["from"]) - START - 2000 <= 200


def _opening(first_said, second_at):
    """An opening line heard at `first_said`, stamped at the offset, with the next line `second_at` after it."""
    chair = "Welcome to Tampa City Council. We would like to call this evening's meeting to order"
    segments = [{"ts": stamp(START), "secs": START, "text": chair},
                {"ts": stamp(START + second_at), "secs": START + second_at, "text": "Here."},
                {"ts": stamp(START + second_at + 3), "secs": START + second_at + 3, "text": "Here."}]
    words = [(w, first_said + 0.35 * i) for i, w in enumerate(drift.vo.normalize_words(chair))]
    return segments, words


def test_an_opening_line_stamped_early_gets_its_own_place():
    video = {"offset_seconds": 28}
    segments, words = _opening(410, 398)
    points = drift.pin_first_line([], video, segments, START, words)
    assert points == [{"from": "9:07:00AM", "offset_seconds": 410}, {"from": stamp(START + 398), "offset_seconds": 28}]
    video["sync_points"] = points
    assert [offset_at(video, START, s["secs"]) for s in segments] == [410, 28, 28]
    # 7/31/25: said just before the roll call, so some of it runs past the next line's stamp
    # and Whisper missed how it began
    segments, words = _opening(559, 39)
    for heard in (words, words[7:]):
        pinned = drift.pin_first_line([], {"offset_seconds": 525}, segments, START, heard)[0]["offset_seconds"]
        assert abs(pinned - 559) <= 2
    assert drift.pin_first_line([], {"offset_seconds": 525}, segments, START, words[-6:]) == []
    segments, words = _opening(410, 398)
    later = [{"from": "9:40:00AM", "offset_seconds": 1}]
    assert drift.pin_first_line(later, {"offset_seconds": 28}, segments, START, words) == points + later


def test_an_opening_line_in_its_place_is_left_alone():
    for said, second in ((29, 398), (435, 398), (20, 398), (32, 3)):  # right; after the next line; early; no gap
        segments, words = _opening(said, second)
        assert drift.pin_first_line([], {"offset_seconds": 28}, segments, START, words) == []
    assert drift.pin_first_line([], {"offset_seconds": 28}, segments, START, []) == []


def test_two_drops_are_found_and_placed():
    """The shape of 1/23/25: 32 s lost after two hours, 20 more half an hour later."""
    mapping, segments, video, listen, _ = meeting(
        3 * 3600, lambda t: 0 if t < 7680 else 32 if t < 9480 else 52)
    samples, points, _ = drift.check_part(mapping, segments, video, listen)
    assert [p["offset_seconds"] for p in points] == [OFFSET - 32, OFFSET - 52]
    for point, true_start in zip(points, (7680, 9480)):
        placed = clock_seconds(point["from"]) - START
        assert 0 <= placed - true_start <= 200
    video["sync_points"] = points
    end = clock_seconds(segments[-1]["ts"])
    assert offset_at(video, START, end) == OFFSET - 52
    assert offset_at(video, START, START + 600) == OFFSET


def test_a_video_minutes_out_is_found_with_the_wider_stretch():
    mapping, segments, video, listen, calls = meeting(2 * 3600, lambda t: 0 if t < 3000 else 200)
    _, points, _ = drift.check_part(mapping, segments, video, listen)
    assert [p["offset_seconds"] for p in points] == [OFFSET - 200]
    assert max(b - a for a, b in calls) == 600


def test_an_opening_offset_that_is_out_is_replaced_from_the_first_line():
    """6/4/26: every line of the opening lands about 15 seconds early."""
    mapping, segments, video, listen, _ = meeting(2 * 3600, lambda t: -15)
    _, points, _ = drift.check_part(mapping, segments, video, listen)
    assert points == [{"from": "9:07:00AM", "offset_seconds": OFFSET + 15}]


def test_small_wander_is_left_alone():
    samples = [{"at": t, "from": stamp(START + t), "drift": d, "lines": 4}
               for t, d in ((90, 1.2), (3000, -2.1), (6000, 3.4), (9000, 0.2))]
    assert points_from(samples, OFFSET, stamp(START)) == []


def test_a_level_takes_the_middle_of_its_samples():
    samples = [{"at": t, "from": stamp(START + t), "drift": d, "lines": 4}
               for t, d in ((90, 0), (3000, -30), (6000, -33), (9000, -32))]
    assert points_from(samples, OFFSET, stamp(START)) == [
        {"from": stamp(START + 3000), "offset_seconds": OFFSET - 32}]


def test_silence_is_not_a_measurement():
    mapping, segments, video, _, _ = meeting(3600, lambda t: 0)
    assert drift.check_part(mapping, segments, video, lambda a, b: []) == (None, None, "no lines matched the audio")


def test_one_matching_line_is_not_enough():
    assert drift.agreed_drift([(0, 12.0)]) is None
    assert drift.agreed_drift([(0, 12.0), (3, -1.0), (4, 0.5)]) == (-0.25, 3, 2)


def test_it_listens_near_both_ends_and_every_45_minutes():
    times = sample_times(4 * 3600)
    assert times[0] == 90 and times[-1] == 4 * 3600 - 90
    assert max(b - a for a, b in zip(times, times[1:])) <= 45 * 60
    assert sample_times(400) == [200]


def test_a_noisy_measure_cannot_run_forever():
    seen = []

    def measure(at, room=None):
        seen.append(at)
        return {"at": at, "from": stamp(START + int(at)), "drift": 50 * (len(seen) % 2), "lines": 2}

    survey(measure, 4 * 3600)
    assert len(seen) <= 24


def test_after_midnight():
    video = {"offset_seconds": 400, "sync_points": [{"from": "12:15:00AM", "offset_seconds": 340}]}
    evening = 17 * 3600
    assert offset_at(video, evening, 23 * 3600) == 400
    assert offset_at(video, evening, 30 * 60) == 340


def test_a_new_offset_clears_what_was_measured_against_the_old_one(tmp_path):
    path = tmp_path / "video_mapping_1.json"
    video = {"video_id": "v", "offset_seconds": 537, "sync_points": [{"from": "9:07:00AM", "offset_seconds": 505}],
             "drift_check": {"samples": []}}
    path.write_text(json.dumps({"meeting_id": 1, "videos": [video]}))
    save_offset_to_mapping(str(path), "v", 537.2)
    assert "sync_points" in json.loads(path.read_text())["videos"][0]
    save_offset_to_mapping(str(path), "v", 540)
    assert json.loads(path.read_text())["videos"][0] == {"video_id": "v", "offset_seconds": 540}
