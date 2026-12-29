"""
YouTube is asked as little as possible, by the right yt-dlp, and not at all for a
while after it refuses.

On 2026-12-23 and 2026-12-29 it asked our downloads to "confirm you're not a bot".
They had been going out through Homebrew's yt-dlp, which has no PO token plugin,
with a new lookup for every sample. Nothing here touches the network.

Run: venv/bin/python -m pytest tests/test_youtube_audio.py
"""

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

import scripts.build.process_video as pv
import scripts.build.transcribe_with_whisper as tw
import src.youtube_audio as ya

REPO_ROOT = Path(__file__).resolve().parents[3]
BOT_CHECK = "ERROR: [youtube] T4-K9ov-kzE: Sign in to confirm you\u2019re not a bot. This helps protect our community."


class FakeYouTube:
    """Stands in for subprocess.run: counts lookups and samples."""

    def __init__(self, life=6 * 3600):
        self.life = life
        self.lookups, self.samples = [], []
        self.lookup_error = None
        self.sample_errors = []

    def __call__(self, cmd, **kwargs):
        if "--write-info-json" in cmd:
            video_id = cmd[-1].split("v=")[1]
            self.lookups.append(video_id)
            if self.lookup_error:
                return subprocess.CompletedProcess(cmd, 1, "", self.lookup_error)
            Path(cmd[cmd.index("-o") + 1].replace("%(id)s", video_id) + ".info.json").write_text(json.dumps({
                "id": video_id, "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
                "formats": [{"url": f"https://rr1.example/videoplayback?expire={int(time.time() + self.life)}&n=1"},
                            {"url": f"https://m.example/hls/expire/{int(time.time() + self.life + 60)}/x.m3u8"}]}))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        assert not any("youtube.com" in str(c) for c in cmd), "a sample must not look the video up again"
        self.samples.append(cmd[cmd.index("--load-info-json") + 1])
        if self.sample_errors:
            raise subprocess.CalledProcessError(1, cmd, b"", self.sample_errors.pop(0).encode())
        if "-g" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "https://m.example/a.m3u8\n", "")
        Path(cmd[cmd.index("-o") + 1]).write_text("180")
        return subprocess.CompletedProcess(cmd, 0, b"8000\n", b"")


@pytest.fixture
def youtube(monkeypatch, tmp_path):
    fake = FakeYouTube()
    monkeypatch.setattr(ya, "CACHE_DIR", tmp_path / "youtube")
    monkeypatch.setattr(ya, "find_ytdlp", lambda: "yt-dlp")
    monkeypatch.setattr(tw, "find_ytdlp", lambda: "yt-dlp")
    monkeypatch.setattr(ya.subprocess, "run", fake)
    monkeypatch.setattr(tw, "audio_seconds", lambda p: float(Path(p).read_text()))
    monkeypatch.setattr(tw.time, "sleep", lambda s: None)
    return fake


# --- the right yt-dlp -------------------------------------------------------

def test_the_one_on_path_is_never_used(monkeypatch, tmp_path):
    other = tmp_path / "bin"
    other.mkdir()
    (other / "yt-dlp").write_text("#!/bin/sh\n")
    (other / "yt-dlp").chmod(0o755)
    monkeypatch.setenv("PATH", str(other))
    venv = tmp_path / "processor" / "venv"
    plugin = venv / "lib/python3.13/site-packages/yt_dlp_plugins/extractor/getpot_bgutil.py"
    for f in (venv / "bin/yt-dlp", plugin, tmp_path / "generate_once.js"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("")
    monkeypatch.setattr(ya, "PROCESSOR_DIR", tmp_path / "processor")
    monkeypatch.setattr(ya, "TOKEN_SCRIPT", tmp_path / "generate_once.js")
    assert ya.find_ytdlp() == str(venv / "bin/yt-dlp")

    plugin.unlink()
    with pytest.raises(ya.SetupProblem, match="PO token plugin"):
        ya.find_ytdlp()


def test_no_script_finds_its_own():
    # Every way to audio goes through src/youtube_audio.py
    for folder in ("scripts", "pipeline", "transcript-cleaner/processor/scripts", "transcript-cleaner/processor/src"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if path.suffix in (".py", ".sh") and path.name != "youtube_audio.py":
                text = path.read_text(errors="replace")
                assert "/bin/yt-dlp" not in text and 'which("yt-dlp")' not in text, path


# --- one lookup per video -----------------------------------------------------

def test_many_samples_cost_one_lookup(youtube):
    for start in (0, 900, 4000, 9000):
        Path(tw.download_audio_sample("abcdefghijk", 180, start)).unlink()
    assert ya.stream_url("abcdefghijk", ["234", "140"]) == ("https://m.example/a.m3u8", "234")
    assert youtube.lookups == ["abcdefghijk"] and len(youtube.samples) == 5


def test_the_saved_lookup_cannot_lead_back_to_youtube(youtube):
    # yt-dlp falls back to webpage_url when a saved lookup fails
    assert "webpage_url" not in json.loads(Path(ya.lookup("abcdefghijk")).read_text())


def test_an_expired_address_is_looked_up_again(youtube):
    youtube.life = ya.EXPIRY_MARGIN_SECONDS - 60
    ya.lookup("abcdefghijk")
    youtube.life = 6 * 3600
    ya.lookup("abcdefghijk")
    ya.lookup("abcdefghijk")
    assert len(youtube.lookups) == 2


def test_a_403_is_worth_one_new_lookup_and_no_more(youtube):
    youtube.sample_errors = ["ERROR: unable to download video data: HTTP Error 403: Forbidden"] * 3
    with pytest.raises(subprocess.CalledProcessError):
        tw.download_audio_sample("abcdefghijk", 180, 900)
    assert len(youtube.lookups) == 2 and len(youtube.samples) == 3


# --- after a refusal ----------------------------------------------------------

def test_what_counts_as_a_refusal():
    assert ya.is_refusal(BOT_CHECK) and ya.is_refusal("Sign in to confirm you're not a bot")
    assert ya.is_refusal("HTTP Error 429: Too Many Requests")
    assert ya.is_refusal("This content isn't available, try again later")
    assert not ya.is_refusal("HTTP Error 403: Forbidden") and not ya.is_refusal("")


def test_the_first_refusal_is_the_last_request(youtube):
    ya.lookup("savedearlier")
    youtube.lookup_error = BOT_CHECK
    with pytest.raises(ya.YouTubeRefused, match="Not asking again until"):
        tw.download_audio_sample("abcdefghijk", 180, 900)
    asked = len(youtube.lookups)
    for video_id in ("abcdefghijk", "anothervideo", "savedearlier"):
        with pytest.raises(ya.YouTubeRefused, match="refused us on"):
            tw.download_audio_sample(video_id, 180, 900)
        with pytest.raises(ya.YouTubeRefused):
            ya.stream_url(video_id, ["140"])
    assert len(youtube.lookups) == asked and not youtube.samples


def test_it_asks_again_after_the_wait_and_before_the_next_weekly_run(youtube):
    now = time.time()
    ya.record_refusal("abcdefghijk", now)
    with pytest.raises(ya.YouTubeRefused):
        ya.check_cooldown(now + ya.COOLDOWN_DAYS * 86400 - 60)
    ya.check_cooldown(now + ya.COOLDOWN_DAYS * 86400 + 60)
    assert ya.COOLDOWN_DAYS < 7


# --- the archive goes on without the audio ------------------------------------

LINE = "GOOD MORNING EVERYONE WELCOME TO THE TAMPA CITY COUNCIL"


@pytest.fixture
def meeting(monkeypatch, tmp_path):
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / "processed_transcript_9_2026-12-17.json").write_text(json.dumps(
        {"meeting_id": 9, "segments": [{"timestamp": "9:04:00AM", "speaker": "", "text": LINE},
                                       {"timestamp": "1:33:00PM", "speaker": "", "text": LINE}]}))
    monkeypatch.setattr(pv, "setup_logging", lambda *a: None)
    monkeypatch.setattr(pv, "calculate_smart_duration", lambda *a, **k: type("W", (), {"start": 0, "duration": 300})())
    monkeypatch.setattr(pv, "whisper_cache_path", lambda *a: tmp_path / "whisper" / "none.json")
    monkeypatch.setattr(pv, "YTDLP_DELAY_SECONDS", 0)
    calls = []

    def refused(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, ya.REFUSED_EXIT, "", "refused")
    monkeypatch.setattr(pv.subprocess, "run", refused)

    def run(*videos):
        path = tmp_path / "video_mapping_9.json"
        path.write_text(json.dumps({"meeting_id": 9, "meeting_date": "2026-12-17", "videos": list(videos)}))
        with pytest.raises(pv.AudioRefused):
            pv.run_pipeline(9, "2026-12-17", meeting_type="City Council", data_dir=tmp_path)
        return json.loads(path.read_text())["videos"], calls
    return run


MORNING = {"video_id": "morning0000", "part": 1, "title": "TCC AM", "duration": "PT3H0M11S",
           "stream_started_at": "2026-12-17T14:00:00Z", "stream_ended_at": "2026-12-17T17:00:00Z"}
AFTERNOON = {"video_id": "afternoon00", "part": 2, "title": "TCC PM", "duration": "PT2H0M11S",
             "stream_started_at": "2026-12-17T18:30:00Z", "stream_ended_at": "2026-12-17T20:30:00Z",
             "transcript_start_time": "1:33:00PM"}


def test_a_refused_meeting_is_placed_by_its_stream_times(meeting):
    videos, calls = meeting(MORNING, AFTERNOON)
    assert [(v["offset_seconds"], v["offset_source"]) for v in videos] == [
        (249, "stream_start"), (189, "stream_start")]
    assert len(calls) == 1, "the second video must not be tried after the first was refused"


def test_a_measured_offset_is_kept(meeting):
    videos, _ = meeting({**MORNING, "offset_seconds": 251}, AFTERNOON)
    assert videos[0]["offset_seconds"] == 251 and "offset_source" not in videos[0]
    assert videos[1]["offset_source"] == "stream_start"


def test_a_recording_that_lost_time_is_not_guessed_at(meeting):
    videos, _ = meeting({**MORNING, "duration": "PT2H45M0S"})
    assert videos[0].get("offset_seconds") is None


# --- the scripts around it ------------------------------------------------------

def test_verify_offset_says_refused_not_wrong(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("verify_offset", REPO_ROOT / "scripts" / "verify-offset.py")
    vo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vo)
    monkeypatch.setattr(vo, "load_mapping", lambda tid: {
        "meeting_id": 9, "meeting_date": "2026-12-17", "videos": [{**MORNING, "offset_seconds": 249}]})
    monkeypatch.setattr(vo, "load_segments", lambda tid: [{"ts": "9:04:00AM", "secs": 32640, "speaker": "", "text": LINE}])

    def refuse(video_id, formats):
        raise ya.YouTubeRefused("YouTube refused us")
    monkeypatch.setattr(vo, "stream_url", refuse)
    monkeypatch.setattr(sys, "argv", ["verify-offset.py", "--tid", "9", "--strict"])
    with pytest.raises(SystemExit) as stop:
        vo.main()
    assert stop.value.code == ya.REFUSED_EXIT
    assert json.loads(capsys.readouterr().out)["refused"] is True


def test_a_video_without_an_offset_never_passes(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("record", REPO_ROOT / "scripts" / "record-offset-verification.py")
    record = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(record)
    monkeypatch.setattr(record, "MAPPING_DIR", tmp_path)
    path = tmp_path / "video_mapping_9.json"
    for offset, status in ((None, "fail"), (0, "skipped")):
        path.write_text(json.dumps({"videos": [{"part": 1, "offset_seconds": offset}]}))
        monkeypatch.setattr(sys, "argv", ["record", "--tid", "9", "--status", "skipped", "--note", "n"])
        record.main()
        assert json.loads(path.read_text())["verification"]["status"] == status


def test_verify_offset_drops_an_address_it_could_not_cut_from(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("verify_offset", REPO_ROOT / "scripts" / "verify-offset.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dropped = []
    monkeypatch.setattr(module, "forget", dropped.append)
    monkeypatch.setattr(module, "extract_clip", lambda *a: False)
    seg = {"ts": "9:10:00AM", "secs": 33000, "text": "words"}
    video = {"video_id": "vid", "offset_seconds": 100, "duration": "PT3H"}
    result = module.run_candidate(video, 32400, seg, str(tmp_path), False, "https://example.invalid/a")
    assert (result["ok"], dropped) == (False, ["vid"])
