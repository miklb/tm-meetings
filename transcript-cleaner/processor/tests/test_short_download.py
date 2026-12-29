"""
A short audio download is retried, and an empty Whisper result is never cached.

On 2026-12-08 two "first 20 minutes" downloads for the 12/3/26 archive came
back as 76s and 86s of silence with yt-dlp reporting success. Whisper found no
speech, the empty result went into data/whisper_cache/, and a plain re-run
would have reused it. The same downloads minutes later held the full window.

Run: venv/bin/python -m pytest tests/test_short_download.py
"""

import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scripts.build.transcribe_with_whisper as tw
from scripts.build.process_video import cached_whisper_has_segments


# --- what counts as short -------------------------------------------------

def test_expected_seconds_is_the_window_inside_a_long_video():
    assert tw.expected_audio_seconds(1200, 0, 8891) == 1200
    assert tw.expected_audio_seconds(360, 590, 7265) == 360


def test_expected_seconds_stops_at_the_end_of_a_short_video():
    assert tw.expected_audio_seconds(1200, 0, 600) == 600
    assert tw.expected_audio_seconds(360, 7000, 7265) == 265


def test_expected_seconds_without_a_video_length_is_the_window():
    assert tw.expected_audio_seconds(1200, 0, None) == 1200


def test_the_12_3_26_downloads_were_short():
    assert tw.is_short_download(85.7, 1200, 0, 8891)
    assert tw.is_short_download(76.6, 892, 0, 5356)


def test_full_downloads_and_keyframe_slack_are_not_short():
    assert not tw.is_short_download(1200.01, 1200, 0, 8891)
    assert not tw.is_short_download(1195.0, 1200, 0, 8891)
    assert not tw.is_short_download(600.0, 1200, 0, 600)


def test_printed_seconds_reads_the_last_line():
    assert tw._printed_seconds(b"7265\n") == 7265.0
    assert tw._printed_seconds(b"NA\n") is None
    assert tw._printed_seconds(b"") is None


# --- retry ----------------------------------------------------------------

class FakeYtdlp:
    """Stands in for subprocess.run: writes the output file, prints the video length."""

    def __init__(self, lengths, video_seconds=8891):
        self.lengths = list(lengths)   # seconds of audio each attempt "downloads"
        self.video_seconds = video_seconds
        self.calls = 0
        self.existed_before = []

    def __call__(self, cmd, **kwargs):
        self.calls += 1
        path = cmd[cmd.index('-o') + 1]
        self.existed_before.append(os.path.exists(path))
        with open(path, 'w') as f:
            f.write(str(self.lengths.pop(0)))
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{self.video_seconds}\n".encode(), stderr=b"")


@pytest.fixture
def fake(monkeypatch):
    def install(lengths, video_seconds=8891):
        ytdlp = FakeYtdlp(lengths, video_seconds)
        monkeypatch.setattr(tw.subprocess, 'run', ytdlp)
        monkeypatch.setattr(tw, 'audio_seconds', lambda p: float(open(p).read()))
        monkeypatch.setattr(tw, 'find_ytdlp', lambda: 'yt-dlp')
        monkeypatch.setattr(tw, 'lookup', lambda video_id: f'{video_id}.info.json')
        monkeypatch.setattr(tw.time, 'sleep', lambda s: None)
        return ytdlp
    return install


def test_a_short_download_is_retried_from_scratch(fake):
    ytdlp = fake([85.7, 1200.0])
    path = tw.download_audio_sample('ToqvR52RiyI', duration=1200)
    assert ytdlp.calls == 2
    assert ytdlp.existed_before == [False, False], "yt-dlp would skip a file that's already there"
    assert float(open(path).read()) == 1200.0
    os.remove(path)


def test_a_download_short_every_time_fails_loudly(fake):
    ytdlp = fake([85.7, 85.7, 85.7])
    with pytest.raises(RuntimeError, match=r'86s of the 1200s requested'):
        tw.download_audio_sample('ToqvR52RiyI', duration=1200)
    assert ytdlp.calls == 3


def test_a_short_video_is_not_retried(fake):
    ytdlp = fake([600.0], video_seconds=600)
    path = tw.download_audio_sample('shortvideo1', duration=1200)
    assert ytdlp.calls == 1
    os.remove(path)


def test_the_video_length_is_asked_for():
    # A later --print stage than the default, which would skip the download.
    src = open(tw.__file__).read()
    assert "'--print', 'after_move:duration'" in src


# --- no empty cache ---------------------------------------------------------

def test_an_empty_transcription_is_not_saved(monkeypatch, tmp_path):
    out = tmp_path / 'ToqvR52RiyI_small_20min.json'
    monkeypatch.setattr(tw, 'transcribe_video', lambda *a, **k: [])
    monkeypatch.setattr(sys, 'argv', ['transcribe_with_whisper.py', '--duration', '1200',
                                      '--model', 'small', '--output', str(out), '--', 'ToqvR52RiyI'])
    with pytest.raises(SystemExit) as exc:
        tw.main()
    assert exc.value.code == tw.NO_SPEECH_EXIT  # not 1: the download was fine
    assert not out.exists()


def test_an_empty_cached_result_does_not_count(tmp_path):
    empty = tmp_path / 'empty.json'
    empty.write_text(json.dumps({'video_id': 'ToqvR52RiyI', 'segments': []}))
    full = tmp_path / 'full.json'
    full.write_text(json.dumps({'segments': [{'start': 1.0, 'end': 2.0, 'text': 'Good morning.'}]}))
    broken = tmp_path / 'broken.json'
    broken.write_text('{')
    assert not cached_whisper_has_segments(empty)
    assert cached_whisper_has_segments(full)
    assert not cached_whisper_has_segments(broken)
