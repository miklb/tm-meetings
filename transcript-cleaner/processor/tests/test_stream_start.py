"""Stream start times: choosing an older meeting's videos by the hours they
cover, and checking Whisper's offsets against them. Times and titles are real
ones from the City's channel; transcripts are cut down to a few lines.
"""
import importlib.util
import json
from pathlib import Path

from scripts.build import process_video
from scripts.build.choose_backfill_videos import choose_range, describe, sync_range
from scripts.build.match_whisper_to_transcript import calculate_smart_duration
from src.sync_points import clock_seconds
from src.youtube_fetcher import YouTubeFetcher
from src.stream_start import (
    estimate_offsets,
    choose_videos, disagreement, duration_seconds, expected_offset, is_council_title,
    lost_seconds, seconds_into_stream,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def upload(video_id, title, started, duration, **extra):
    return {"video_id": video_id, "title": title, "session": None, "published_at": started,
            "duration": duration, "stream_started_at": started, "chapters": [], **extra}


# 5/18/23: titles sort part 2 first, and neither says "City Council"
MAY18_1 = upload("aYx4HqoV16g", "TCC 5/18/23", "2023-05-18T12:55:00Z", "PT3H10M")
MAY18_2 = upload("Jk3FjnyMk1M", "TCC pt.2 5/18/23", "2023-05-18T17:30:00Z", "PT2H20M")
MAY18_LINES = ["9:03:10AM", "9:40:00AM", "10:20:00AM", "11:53:09AM",
               "1:36:05PM", "2:00:13PM", "3:30:45PM"]


def test_filler_is_counted_however_long_it_runs():
    """12/10/26 CRA: live at 8:56:15, gaveled in at 9:05:34; Whisper found the line at 568s."""
    video = upload("KCuTJIwkIJI", "Community Redevelopment Agency - 12/10/26",
                   "2026-12-10T13:56:15Z", "PT1H54M20S", offset_seconds=568)
    assert seconds_into_stream(video["stream_started_at"], "2026-12-10", "9:05:34AM") == 559
    assert disagreement(video, "2026-12-10", "9:05:34AM") == 0
    # Gaveling in a quarter hour later moves the line, not the start of the video
    assert expected_offset(video, "2026-12-10", "9:20:34AM") == 568 + 900


def test_summer_and_winter_hours():
    assert seconds_into_stream("2023-07-13T13:00:00Z", "2023-07-13", "9:00:00AM") == 0
    assert seconds_into_stream("2023-12-07T14:00:00Z", "2023-12-07", "9:00:00AM") == 0


def test_past_midnight_belongs_to_the_same_stream():
    assert seconds_into_stream("2025-01-28T21:56:00Z", "2025-01-28", "12:10:00AM") == (7 * 60 + 14) * 60


def test_line_before_the_stream_is_negative_and_junk_is_none():
    assert seconds_into_stream("2024-11-14T22:13:00Z", "2024-11-14", "05:05:00PM") == -480
    assert seconds_into_stream("2024-11-14T22:13:00Z", "2024-11-14", "[music]") is None


def test_parts_follow_the_clock_not_the_titles():
    choice = choose_videos(MAY18_LINES, "2023-05-18", [MAY18_2, MAY18_1])
    assert [(v["part"], v["video_id"], v["lines"]) for v in choice["videos"]] == [
        (1, "aYx4HqoV16g", 4), (2, "Jk3FjnyMk1M", 3)]
    assert "transcript_start_time" not in choice["videos"][0]
    assert choice["videos"][1]["transcript_start_time"] == "1:36:05PM"
    assert describe(choice) == []


def test_cra_and_evening_meeting_on_one_day_get_their_own_videos():
    """5/11/23: today's title search hands the CRA the evening council video."""
    cra = upload("cra", "CRA 5/11/23", "2023-05-11T12:55:00Z", "PT3H")
    pm = upload("pm", "TCC PM 5/11/23", "2023-05-11T20:55:00Z", "PT4H")
    morning = choose_videos(["9:02:00AM", "10:00:00AM", "11:00:00AM"], "2023-05-11", [pm, cra])
    evening = choose_videos(["5:02:00PM", "6:00:00PM", "7:00:00PM"], "2023-05-11", [pm, cra])
    assert [v["video_id"] for v in morning["videos"]] == ["cra"]
    assert [v["video_id"] for v in evening["videos"]] == ["pm"]


def test_other_boards_and_other_days_are_left_out():
    vrb = upload("vrb", "Variance Review Board 5/18/23", "2023-05-18T12:50:00Z", "PT5H")
    next_day = upload("next", "TCC 5/19/23", "2023-05-19T12:55:00Z", "PT5H")
    choice = choose_videos(MAY18_LINES, "2023-05-18", [vrb, next_day, MAY18_1, MAY18_2])
    assert [v["video_id"] for v in choice["videos"]] == ["aYx4HqoV16g", "Jk3FjnyMk1M"]
    assert is_council_title("TCCPM 7/20/23") and is_council_title("CRA11/9/23")
    assert not is_council_title("Architectural Review Commission 1/4/27")


def test_a_stray_stamp_does_not_pull_in_a_video():
    """1/28/25: one line of an evening meeting is stamped 05:09:34AM."""
    pm = upload("pm", "Tampa City Council PM - 01/28/25", "2025-01-28T21:56:00Z", "PT6H20M")
    lines = ["05:09:22PM", "05:09:34PM", "05:09:34AM", "05:09:40PM", "9:00:00PM"]
    choice = choose_videos(lines, "2025-01-28", [pm])
    assert [v["lines"] for v in choice["videos"]] == [4]
    assert choice["uncovered"] == [{"first": "05:09:34AM", "last": "05:09:34AM", "lines": 1}]


def test_missing_stretch_and_uploaded_replacement_are_reported():
    """8/24/23: the stream dropped at 10:48 and the City uploaded the rest without a start time."""
    one = upload("one", "TCC 8/24/23", "2023-08-24T12:56:00Z", "PT1H52M")
    two = upload("two", "TCC 8/24/23 part 2", "2023-08-24T15:41:00Z", "PT48M")
    extra = upload("1osdVI8YFT4", "TCC 8-24-23 part 1a", None, "PT57M29S")
    lines = ["9:04:00AM", "10:00:00AM", "10:40:00AM", "10:51:00AM", "11:39:00AM",
             "11:50:48AM", "12:00:00PM", "12:26:38PM"]
    choice = choose_videos(lines, "2023-08-24", [extra, two, one])
    assert [v["video_id"] for v in choice["videos"]] == ["one", "two"]
    assert describe(choice) == [
        "no video for 2 line(s), 10:51:00AM to 11:39:00AM",
        "uploaded afterward, no start time: TCC 8-24-23 part 1a (PT57M29S, 1osdVI8YFT4)"]


def test_no_live_stream_says_so():
    choice = choose_videos(["9:00:00AM", "9:10:00AM", "9:20:00AM"], "2024-09-17", [])
    assert choice["videos"] == [] and describe(choice) == ["no live stream covers this transcript"]


def test_a_stream_that_has_not_run_has_no_length():
    assert duration_seconds("P0D") == 0
    assert duration_seconds(None) == 0
    assert duration_seconds("PT3H1M45S") == 10905


def _data_dir(tmp_path, date="2023-05-18", lines=MAY18_LINES, meeting_id=2477):
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / f"processed_transcript_{meeting_id}_{date}.json").write_text(json.dumps({
        "meeting_id": str(meeting_id),
        "segments": [{"timestamp": t, "speaker": "Chair", "text": "Good morning."} for t in lines]}))
    return tmp_path


def test_saved_mapping_carries_start_times_and_no_offset_or_type(tmp_path):
    data = _data_dir(tmp_path)
    counts = choose_range("2023-05-01", "2023-05-31", [MAY18_2, MAY18_1], data_dir=data)
    assert counts == {"saved": 1, "already": 0, "none": 0, "look": 0}
    mapping = json.loads((data / "video_mapping_2477.json").read_text())
    assert "meeting_type" not in mapping
    assert [v["stream_started_at"] for v in mapping["videos"]] == [
        "2023-05-18T12:55:00Z", "2023-05-18T17:30:00Z"]
    assert all("offset_seconds" not in v and "lines" not in v for v in mapping["videos"])


def test_dry_run_writes_nothing_and_an_existing_mapping_is_left_alone(tmp_path):
    data = _data_dir(tmp_path)
    choose_range("2023-05-01", "2023-05-31", [MAY18_1], data_dir=data, dry_run=True)
    assert not (data / "video_mapping_2477.json").exists()
    (data / "video_mapping_2477.json").write_text('{"mine": true}')
    counts = choose_range("2023-05-01", "2023-05-31", [MAY18_1], data_dir=data)
    assert counts["already"] == 1
    assert (data / "video_mapping_2477.json").read_text() == '{"mine": true}'


def test_a_short_recording_lost_time():
    """Live and recorded lengths of three real videos."""
    steady = upload("aYx4HqoV16g", "TCC 5/18/23", "2023-05-18T12:55:00Z", "PT3H10M8S",
                    stream_ended_at="2023-05-18T16:05:00Z")
    assert lost_seconds(steady) == 3
    slipped = upload("QAwtIlIMN58", "Tampa City Council - 01/23/25", "2025-01-23T13:56:00Z", "PT3H10M",
                     stream_ended_at="2025-01-23T17:06:36Z")
    assert lost_seconds(slipped) == 47
    assert lost_seconds(upload("up", "TCC 8-24-23 part 1a", None, "PT57M29S")) is None
    assert lost_seconds(upload("on", "TCC 5/18/23", "2023-05-18T12:55:00Z", "PT3H")) is None


def _ended(video, at):
    return {**video, "stream_ended_at": at}


def test_sync_estimates_what_is_whole_and_leaves_the_rest_for_audio(tmp_path, capsys):
    data = _data_dir(tmp_path)
    whole = _ended(MAY18_1, "2023-05-18T16:04:49Z")   # PT3H10M, 11 s longer than live
    short = _ended(MAY18_2, "2023-05-18T19:51:00Z")   # PT2H20M of 2:21:00
    choose_range("2023-05-01", "2023-05-31", [whole, short], data_dir=data)
    counts = sync_range("2023-05-01", "2023-05-31", [whole, short], data_dir=data)
    assert counts == {"synced": 1, "left": 1, "meetings_ready": 0, "meetings_waiting": 1}
    one, two = json.loads((data / "video_mapping_2477.json").read_text())["videos"]
    assert (one["offset_seconds"], one["offset_source"]) == (490 + 9, "stream_start")
    assert "offset_seconds" not in two
    assert "NEEDS AUDIO: part 2, TCC pt.2 5/18/23: recording is 71s short" in capsys.readouterr().out


def test_sync_leaves_measured_offsets_and_title_found_videos_alone(tmp_path):
    data = _data_dir(tmp_path)
    path = data / "video_mapping_2477.json"
    measured = {**_ended(MAY18_1, "2023-05-18T16:04:49Z"), "part": 1, "offset_seconds": 505}
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [measured]}))
    assert sync_range("2023-05-01", "2023-05-31", [], data_dir=data)["synced"] == 0
    assert json.loads(path.read_text())["videos"][0]["offset_seconds"] == 505
    by_title = {"video_id": "t", "title": "TCC 5/18/23", "part": 1}
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [by_title]}))
    sync_range("2023-05-01", "2023-05-31", [], data_dir=data)
    assert json.loads(path.read_text())["videos"] == [by_title]


def test_whisper_replaces_an_estimate(tmp_path):
    path = tmp_path / "video_mapping_1.json"
    path.write_text(json.dumps({"meeting_id": 1, "videos": [
        {"video_id": "v", "offset_seconds": 499, "offset_source": "stream_start"}]}))
    process_video.save_offset_to_mapping(str(path), "v", 501)
    assert json.loads(path.read_text())["videos"][0] == {"video_id": "v", "offset_seconds": 501}


def _window(tmp_path, video, first="9:03:10AM", date="2023-05-18"):
    data = _data_dir(tmp_path, date=date, lines=[first, "9:40:00AM"])
    mapping = data / "video_mapping_2477.json"
    mapping.write_text(json.dumps({"meeting_id": 2477, "meeting_date": date, "videos": [video]}))
    transcript = data / "processed" / f"processed_transcript_2477_{date}.json"
    return tuple(calculate_smart_duration(str(mapping), str(transcript), video["video_id"]))


def test_whisper_listens_around_the_expected_spot(tmp_path):
    # 11/2/23 part 2: live at 1:56:05, first line 2:05:50, so 9:45 in plus the usual 9 s
    part2 = upload("UN6W83Je8y4", "TCC 11/2/23 PT. 2", "2023-11-02T17:56:05Z", "PT4H7M24S",
                   part=2, transcript_start_time="2:05:50PM")
    assert _window(tmp_path, part2, date="2023-11-02") == (594 - 60, 300)


def test_window_starts_at_zero_when_the_stream_started_late(tmp_path):
    late = upload("late", "TCC 5/18/23", "2023-05-18T13:10:00Z", "PT3H", part=1)
    assert _window(tmp_path, late) == (0, 240)


def _dec17(tmp_path):
    """12/17/26 part 2: the opening line is stamped 6.5 minutes before it was said."""
    part2 = upload("x7H5cCRyz0o", "TCC PM 12/17/26", "2026-12-17T17:56:57Z", "PT3H3M41S",
                   part=2, transcript_start_time="12:57:15PM")
    data = _data_dir(tmp_path, meeting_id=2724, date="2026-12-17", lines=[
        "9:07:20AM", "11:58:04AM", "12:57:15PM", "1:03:53PM", "1:03:55PM", "1:03:56PM", "1:03:58PM"])
    mapping = data / "video_mapping_2724.json"
    mapping.write_text(json.dumps({"meeting_id": 2724, "meeting_date": "2026-12-17", "videos": [part2]}))
    return part2, mapping, data / "processed" / "processed_transcript_2724_2026-12-17.json"


def test_window_reaches_the_lines_after_an_opening_stamped_too_early(tmp_path):
    part2, mapping, transcript = _dec17(tmp_path)
    # stream start + 27 s, then 401 s to the fourth line and a minute more
    assert tuple(calculate_smart_duration(str(mapping), str(transcript), part2["video_id"])) == (0, 27 + 401 + 60)


def _run_one(monkeypatch, tmp_path, exit_codes):
    """process_single_video with the transcriber's exit codes supplied; returns its result and the lengths asked for."""
    part2, mapping, transcript = _dec17(tmp_path)
    asked = []

    def run(cmd, **kwargs):
        asked.append(int(cmd[cmd.index("--duration") + 1]))
        return process_video.subprocess.CompletedProcess(cmd, exit_codes[len(asked) - 1], stderr="")
    monkeypatch.setattr(process_video.subprocess, "run", run)
    monkeypatch.setattr(process_video.time, "sleep", lambda *a: None)
    monkeypatch.setattr(process_video, "whisper_cache_path", lambda *a: tmp_path / "cache" / "none.json")
    monkeypatch.setattr(process_video, "calculate_offset", lambda *a, **k: 27)
    return process_video.process_single_video(part2, transcript, mapping, "small", "2026-12-17"), asked


def test_silence_in_the_short_window_tries_the_longer_one(monkeypatch, tmp_path):
    result, asked = _run_one(monkeypatch, tmp_path, [process_video.NO_SPEECH_EXIT, 0])
    assert (result["status"], result["offset"], asked) == ("success", 27, [488, 900])


def test_a_refused_download_is_not_asked_for_again(monkeypatch, tmp_path):
    result, asked = _run_one(monkeypatch, tmp_path, [1])
    assert (result["status"], len(asked)) == ("transcription_failed", 1)


def test_without_a_start_time_the_window_is_the_usual_one(tmp_path):
    assert _window(tmp_path, {"video_id": "new", "part": 1}) == (0, 300 + 190 + 180)


def _run_with_stubbed_whisper(monkeypatch, data, offsets):
    """process_video end to end, with Whisper's answers supplied."""
    def fake(video, transcript_path, mapping_path, *args, **kwargs):
        process_video.save_offset_to_mapping(str(mapping_path), video["video_id"], offsets[video["video_id"]])
        return {"status": "success"}
    monkeypatch.setattr(process_video, "process_single_video", fake)
    monkeypatch.setattr(process_video, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(process_video.time, "sleep", lambda *a: None)
    return process_video.run_pipeline(2477, "2023-05-18", data_dir=data, skip_fetch=True)


def test_sync_keeps_the_chosen_boundaries(monkeypatch, tmp_path):
    data = _data_dir(tmp_path)
    choose_range("2023-05-01", "2023-05-31", [MAY18_2, MAY18_1], data_dir=data)
    monkeypatch.setattr(process_video, "detect_gaps",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("gap detection ran")))
    assert _run_with_stubbed_whisper(monkeypatch, data, {"aYx4HqoV16g": 499, "Jk3FjnyMk1M": 374})
    videos = json.loads((data / "video_mapping_2477.json").read_text())["videos"]
    assert videos[1]["transcript_start_time"] == "1:36:05PM"


def _audit(monkeypatch, data):
    spec = importlib.util.spec_from_file_location("audit_offsets", REPO_ROOT / "scripts" / "audit-video-offsets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "MAPPING_DIR", str(data))
    monkeypatch.setattr(module, "PROCESSED_DIR", str(data / "processed"))
    return module.audit(tid=2477, check_db=False)


def test_audit_holds_a_meeting_when_whisper_and_the_start_time_disagree(monkeypatch, tmp_path, capsys):
    data = _data_dir(tmp_path)
    choose_range("2023-05-01", "2023-05-31", [MAY18_2, MAY18_1], data_dir=data)
    path = data / "video_mapping_2477.json"
    mapping = json.loads(path.read_text())
    # 9:03:10 is 490s after 8:55:00, 1:36:05 is 365s after 1:30:00; plus the usual 9s
    mapping["videos"][0]["offset_seconds"], mapping["videos"][1]["offset_seconds"] = 499, 374 + 30
    path.write_text(json.dumps(mapping))
    assert _audit(monkeypatch, data) == 0
    mapping["videos"][1]["offset_seconds"] = 374 + 31
    path.write_text(json.dumps(mapping))
    capsys.readouterr()
    assert _audit(monkeypatch, data) == 1
    assert "START TIME DISAGREES: offset=405s is +31s" in capsys.readouterr().out


def test_audit_accepts_an_offset_the_late_listen_has_settled(monkeypatch, tmp_path):
    """7/31/25: the transcript's clock opens a minute out, so Whisper's opening offset
    is right there and the start time's is right later. Sync points carry both."""
    data = _data_dir(tmp_path)
    video = {**upload("a", "TCC 5/18/23", "2023-05-18T12:55:00Z", "PT8H"), "part": 1, "offset_seconds": 560}
    path = data / "video_mapping_2477.json"
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [video]}))
    assert _audit(monkeypatch, data) == 1
    video["sync_points"] = [{"from": "9:40:00AM", "offset_seconds": 499}]
    video["drift_check"] = {"samples": []}
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [video]}))
    assert _audit(monkeypatch, data) == 0


def test_audit_accepts_a_recess_cut_out_of_the_video(monkeypatch, tmp_path, capsys):
    """1/9/25: the City reposted the meeting without its recess, so the video is
    shorter than the meeting. A sync point where it resumes accounts for that."""
    data = _data_dir(tmp_path)
    stamps = [s["timestamp"] for s in json.loads(
        next((data / "processed").glob("processed_transcript_2477_*.json")).read_text())["segments"]]
    first, last = clock_seconds(stamps[0]), clock_seconds(stamps[-1])
    length = last - first - 1200 + 60
    video = {"video_id": "repost", "title": "TCC 5/18/23", "part": 1, "offset_seconds": 5,
             "duration": f"PT{length // 3600}H{length % 3600 // 60}M{length % 60}S"}
    path = data / "video_mapping_2477.json"
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [video]}))
    assert _audit(monkeypatch, data) == 1
    assert "OVERSHOOT" in capsys.readouterr().out
    video["sync_points"] = [{"from": stamps[-1], "offset_seconds": 5 - 1200}]
    path.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [video]}))
    assert _audit(monkeypatch, data) == 0


def test_a_recording_a_few_seconds_short_is_still_estimated():
    """1/30/25 is 21 seconds short: a link into it is out by that at most."""
    def left(seconds_short):
        video = {**upload("a", "TCC 5/18/23", "2023-05-18T13:00:00Z", f"PT1H0M{11 + 30 - seconds_short}S"),
                 "stream_ended_at": "2023-05-18T14:00:30Z", "part": 1}
        return estimate_offsets({"meeting_date": "2023-05-18", "videos": [video]}, "9:05:00AM")
    assert left(21) == []
    assert left(26) == ["part 1, TCC 5/18/23: recording is 26s short"]


def _fetcher(live):
    class Reply:
        def __init__(self, value): self.value = value
        def execute(self): return self.value

    class Api:
        asked = []
        def search(self): return self
        def videos(self): return Videos()
        def list(self, **kwargs):
            return Reply({"items": [{"id": {"videoId": "v"}, "snippet": {
                "title": "Tampa City Council - 12/17/26", "publishedAt": "2026-12-18T05:05:08Z"}}]})

    class Videos:
        def list(self, **kwargs):
            Api.asked.append(kwargs["part"])
            return Reply({"items": [{"contentDetails": {"duration": "PT3H1M45S"},
                                     "snippet": {"description": ""}, **live}]})

    fetcher = YouTubeFetcher.__new__(YouTubeFetcher)
    fetcher.youtube = Api()
    return fetcher, Api


def test_new_meetings_record_when_the_stream_ran_without_another_request():
    fetcher, api = _fetcher({"liveStreamingDetails": {
        "actualStartTime": "2026-12-17T13:56:58Z", "actualEndTime": "2026-12-17T16:58:32Z"}})
    (video,) = fetcher.find_videos_for_meeting("2026-12-17", "City Council")
    assert (video["stream_started_at"], video["stream_ended_at"]) == ("2026-12-17T13:56:58Z", "2026-12-17T16:58:32Z")
    assert len(api.asked) == 1


def test_an_uploaded_video_has_no_stream_times():
    fetcher, _ = _fetcher({})
    (video,) = fetcher.find_videos_for_meeting("2026-12-17", "City Council")
    assert "stream_started_at" not in video


def test_no_match_near_the_expected_spot_tries_the_longer_window(monkeypatch, tmp_path):
    data = _data_dir(tmp_path)
    video = {**MAY18_1, "part": 1}
    mapping = data / "video_mapping_2477.json"
    mapping.write_text(json.dumps({"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": [video]}))
    windows = []

    def cache(video_id, model, start, duration):
        windows.append((start, duration))
        path = tmp_path / f"{start}_{duration}.json"
        path.write_text(json.dumps({"segments": [{"start": 0}]}))
        return path
    monkeypatch.setattr(process_video, "whisper_cache_path", cache)
    monkeypatch.setattr(process_video.time, "sleep", lambda *a: None)
    monkeypatch.setattr(process_video, "calculate_offset", lambda path, *a, **k: 497 if "0_670" in path else None)
    transcript = data / "processed" / "processed_transcript_2477_2023-05-18.json"
    result = process_video.process_single_video(video, transcript, mapping, "small", "2023-05-18")
    assert windows == [(439, 300), (0, 670)]
    assert (result["status"], result["offset"]) == ("success", 497)


def test_audit_ignores_videos_without_a_start_time(monkeypatch, tmp_path):
    """An uploaded video, or one synced before start times were recorded."""
    data = _data_dir(tmp_path)
    videos = [{"video_id": "a", "part": 1, "duration": "PT8H", "offset_seconds": 1200}]
    (data / "video_mapping_2477.json").write_text(json.dumps(
        {"meeting_id": 2477, "meeting_date": "2023-05-18", "videos": videos}))
    assert _audit(monkeypatch, data) == 0
