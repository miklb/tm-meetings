#!/usr/bin/env python3
"""
Transcribe YouTube video with Whisper and save output.

This script ONLY does transcription - no matching, no offset calculation.
Just downloads audio, transcribes it, and saves the result.
"""

import logging
from faster_whisper import WhisperModel
import sys
import json
import subprocess
import tempfile
import time
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from src.youtube_audio import (  # noqa: E402
    REFUSED_EXIT, SetupProblem, YouTubeRefused, find_ytdlp, forget, is_refusal, lookup, record_refusal)

logger = logging.getLogger(__name__)

# The CTranslate2 weights come from Systran's Hugging Face repos. Unpinned,
# WhisperModel('small') asks the hub what `main` points to on every run and
# would pull new weights mid archive build the day Systran pushes any, so the
# sync could shift between one meeting and the next. With a full commit hash
# that is already in ~/.cache/huggingface, huggingface_hub returns the cached
# snapshot without a network call. Hashes recorded 2026-10-14 from each
# repo's refs/main. To move to newer weights: delete the pin, run once, copy
# the new hash from refs/main back here.
PINNED_REVISIONS = {
    'base': 'ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66',
    'small': '536b0662742c02347bc0e980a01041f333bce120',
}


def model_revision(model_name):
    """Pinned Hugging Face commit for a model size; None (hub `main`) when unpinned."""
    return PINNED_REVISIONS.get(model_name)


# A section download can come back short without yt-dlp failing. On
# 2026-12-08 two "first 20 minutes" grabs held 76s and 86s of silence, Whisper
# found no speech, and the empty result was cached, so a re-run reused it; the
# same commands minutes later returned the full window. Cuts land on keyframes,
# so a few seconds either way is normal.
SHORT_DOWNLOAD_RATIO = 0.9


def expected_audio_seconds(duration, start=0, video_seconds=None):
    """Seconds a section download should hold: the window, or what's left of the video."""
    if video_seconds is None:
        return duration
    return max(0, min(duration, video_seconds - start))


def is_short_download(actual_seconds, duration, start=0, video_seconds=None):
    """True when a downloaded section holds well under the audio it should."""
    return actual_seconds < SHORT_DOWNLOAD_RATIO * expected_audio_seconds(duration, start, video_seconds)


def audio_seconds(path):
    """Length of an audio file in seconds (ffprobe ships with the ffmpeg yt-dlp needs)."""
    out = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
        check=True, capture_output=True, text=True,
    )
    return float(out.stdout.strip())


def _printed_seconds(stdout):
    """The video length yt-dlp printed (`--print after_move:duration`), or None."""
    lines = stdout.decode(errors='replace').strip().splitlines() if stdout else []
    try:
        return float(lines[-1])
    except (IndexError, ValueError):
        return None


def download_audio_sample(video_id, duration=300, start=0):
    """Download N seconds of YouTube video audio starting at a given offset.

    Uses yt-dlp's --download-sections to only fetch the relevant portion
    of the video, avoiding a full 3-hour download for a 5-minute clip.
    A download that comes back short is retried like a failed one. The video
    is looked up once however many samples are taken (src/youtube_audio.py);
    raises YouTubeRefused, without a retry, when YouTube turns us away.
    """
    audio_path = tempfile.mktemp(suffix='.mp3')

    end = start + duration
    cmd = [
        find_ytdlp(),
        '--extract-audio',
        '--audio-format', 'mp3',
        '--audio-quality', '5',
        '--download-sections', f'*{start}-{end}',
    ]
    if start > 0:
        # Without this, yt-dlp cuts at the nearest keyframe BEFORE the
        # requested start, so the extracted audio leads the requested time by
        # up to ~10s and every shifted timestamp inherits that error.
        cmd.append('--force-keyframes-at-cuts')
    # The full video length, printed once the file is in place (a later stage
    # than the default, so it doesn't turn the run into a simulation): a short
    # video legitimately ends before the window does.
    cmd += ['--print', 'after_move:duration', '-o', audio_path]

    # YouTube 403s the client yt-dlp falls back to on an intermittent,
    # per-URL basis; a fresh address usually lands (observed 2026-08-17: same
    # command failing and succeeding minutes apart). That costs a lookup, so
    # it is done once. A short download is tried again from the same address.
    attempts = 3
    looked_up_again = False
    for attempt in range(1, attempts + 1):
        try:
            done = subprocess.run([*cmd, '--load-info-json', lookup(video_id)], check=True, capture_output=True)
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode(errors='replace')
            if is_refusal(stderr):
                raise record_refusal(video_id) from e
            if not looked_up_again:
                forget(video_id)
                looked_up_again = True
            stderr_tail = '\n'.join(stderr.strip().splitlines()[-4:])
            if attempt == attempts:
                print(f"yt-dlp failed after {attempts} attempts; last stderr:\n{stderr_tail}")
                raise
            print(f"yt-dlp attempt {attempt}/{attempts} failed (retrying in 30s):\n{stderr_tail}")
            time.sleep(30)
            continue

        video_seconds = _printed_seconds(done.stdout)
        got = audio_seconds(audio_path)
        if not is_short_download(got, duration, start, video_seconds):
            return audio_path
        want = expected_audio_seconds(duration, start, video_seconds)
        short = f"download held {got:.0f}s of the {want:.0f}s requested"
        # yt-dlp skips a file that's already there, so clear it before retrying.
        os.remove(audio_path)
        if attempt == attempts:
            raise RuntimeError(f"yt-dlp {short} after {attempts} attempts ({video_id})")
        print(f"yt-dlp attempt {attempt}/{attempts}: {short} (retrying in 30s)")
        time.sleep(30)


def transcribe_video(video_id, duration=300, model_name='base', start=0):
    """
    Transcribe video with Whisper.
    
    Args:
        video_id: YouTube video ID
        duration: Seconds of audio to transcribe
        model_name: Whisper model name
        start: Seconds into the video to start extracting audio.
               When > 0, segment timestamps are shifted so they represent
               absolute video time (not time-since-extraction-start).
    
    Returns list of segments with:
    - start: seconds from video start (absolute); snapped to the first
      word's aligned timestamp when word timestamps are available
    - end: seconds from video start (absolute)
    - text: transcribed text
    - no_speech_prob: probability the segment is not speech
    - words: per-word {start, end, word} timing (when available)
    """
    if start > 0:
        logger.info("Downloading %ds of audio from %s (starting at %ds / %d:%02d)...",
                    duration, video_id, start, start // 60, start % 60)
    else:
        logger.info("Downloading first %ds of audio from %s...", duration, video_id)
    audio_path = download_audio_sample(video_id, duration, start)

    revision = model_revision(model_name)
    if revision:
        logger.info("Loading faster-whisper model '%s' (cpu/int8, pinned %s)...", model_name, revision[:8])
    else:
        logger.warning("Loading faster-whisper model '%s' (cpu/int8) UNPINNED: follows hub `main`, "
                       "may download new weights", model_name)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", revision=revision)

    logger.info("Transcribing %s...", audio_path)
    seg_iter, _info = model.transcribe(
        audio_path,
        word_timestamps=True,
        vad_filter=True,
    )

    segments = []
    for seg in seg_iter:
        entry = {
            'start': seg.start,
            'end': seg.end,
            'text': seg.text,
            'no_speech_prob': seg.no_speech_prob,
        }
        if seg.words:
            # Word timestamps come from acoustic alignment and are far more
            # precise than segment boundaries, which drift after music/silence.
            entry['start'] = seg.words[0].start
            entry['end'] = seg.words[-1].end
            entry['words'] = [
                {'start': w.start, 'end': w.end, 'word': w.word}
                for w in seg.words
            ]
        segments.append(entry)

    # Clean up
    os.remove(audio_path)

    # Shift timestamps to absolute video time when audio was extracted
    # from a non-zero start point
    if start > 0:
        for seg in segments:
            seg['start'] += start
            seg['end'] += start
            for w in seg.get('words', []):
                w['start'] += start
                w['end'] += start
        logger.info("  Shifted %d segment timestamps by +%ds", len(segments), start)

    return segments


NO_SPEECH_EXIT = 4  # the audio came through and nobody spoke in it: listen elsewhere


def main():
    import argparse
    # Import here to avoid circular imports when used as a library
    from src.logging_config import setup_logging

    parser = argparse.ArgumentParser(
        description="Transcribe a YouTube video with Whisper and save JSON output."
    )
    parser.add_argument("video_id", help="YouTube video ID")
    parser.add_argument("--duration", type=int, default=300,
                        help="Sample duration in seconds (default: 300)")
    parser.add_argument("--start", type=int, default=0,
                        help="Start offset in video seconds (default: 0)")
    parser.add_argument("--model", default="base",
                        help="Whisper model: tiny/base/small/medium (default: base)")
    parser.add_argument("--output", default=None,
                        help="Output JSON file (default: whisper_<video_id>.json)")
    parser.add_argument("--log-date", default=None,
                        help="Meeting date YYYY-MM-DD — routes logs to that meeting's log file")
    args = parser.parse_args()

    setup_logging(args.log_date)

    video_id = args.video_id
    duration = args.duration
    start = args.start
    model_name = args.model
    output_file = args.output or f"whisper_{video_id}.json"

    # Transcribe
    try:
        segments = transcribe_video(video_id, duration, model_name, start)
    except YouTubeRefused as e:
        logger.error("%s", e)
        sys.exit(REFUSED_EXIT)
    except SetupProblem as e:
        logger.error("%s", e)
        sys.exit(1)

    # The output is process_video.py's cache: an empty one would be reused on
    # every re-run instead of transcribing again.
    if not segments:
        logger.error("No speech in the Whisper output for %s; not saving %s", video_id, output_file)
        sys.exit(NO_SPEECH_EXIT)

    # Save to JSON
    output_data = {
        'video_id': video_id,
        'audio_start': start,
        'duration': duration,
        'model': model_name,
        'model_revision': model_revision(model_name),
        'segments': segments
    }

    with open(output_file, 'w') as f:
        json.dump(output_data, f, indent=2)

    logger.info("\n✓ Saved %d segments to %s", len(segments), output_file)

    # Log full transcription at DEBUG so it appears in the log file but not console
    logger.debug("\nTranscription:")
    for seg in segments:
        start_min = int(seg['start'] // 60)
        start_sec = int(seg['start'] % 60)
        logger.debug("  [%d:%02d] %s", start_min, start_sec, seg['text'])


if __name__ == '__main__':
    main()
