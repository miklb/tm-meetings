"""
Everything this repo asks YouTube for audio with goes through here.

YouTube asked our downloads to "confirm you're not a bot" on 2026-12-23 and again
on 2026-12-29. YouTube doesn't say what sets that off. Three things we were doing
may have helped, and this module is where they are kept from happening again:

  1. The wrong yt-dlp. The setup that works is the one in the processor venv, with
     the PO token plugin (WORKFLOW.md, "yt-dlp maintenance"). A script
     started without activating the venv found Homebrew's, which has no plugin.
     find_ytdlp() returns the venv's, or stops.
  2. A lookup per sample. Asking what a video's streams are is the request YouTube
     checks. lookup() asks once per video and saves the answer; every sample after
     that is cut from the saved stream address, by any script, until it expires.
  3. Asking again after a refusal. The first one is written down, and nothing here
     asks again for COOLDOWN_DAYS.

Never answer the check with a Google account's cookies: yt-dlp warns that it can
get the account banned.
"""

import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

PROCESSOR_DIR = Path(__file__).resolve().parent.parent
TOKEN_SCRIPT = Path.home() / "bgutil-ytdlp-pot-provider" / "server" / "build" / "generate_once.js"

# Outside the repo: a refusal is about this computer's address, whichever checkout
# asked, and the saved stream addresses carry that address and a token.
CACHE_DIR = Path.home() / ".cache" / "tampa-meetings" / "youtube"

COOLDOWN_DAYS = 5           # short of a week, so a Tuesday's refusal doesn't stop the next one
LOOKUP_TIMEOUT_SECONDS = 180  # an old yt-dlp has hung on some videos; a token takes a while to make
EXPIRY_MARGIN_SECONDS = 600
UNDATED_LIFE_SECONDS = 3 * 3600  # an address that doesn't say when it expires

# A script's exit code when YouTube refused: not a failure of the work itself.
REFUSED_EXIT = 3

# A 403 is not here: YouTube gives those out now and then, and a new lookup clears it.
_REFUSED_RE = re.compile(
    r"confirm you.{1,3}re not a bot|HTTP Error 429|Too Many Requests"
    r"|content isn.{1,3}t available, try again later", re.IGNORECASE)
_EXPIRE_RE = re.compile(r"[?&/]expire[=/](\d{10})\b")


class YouTubeRefused(RuntimeError):
    """YouTube asked for proof that we aren't a bot, now or within COOLDOWN_DAYS."""


class SetupProblem(RuntimeError):
    """The yt-dlp with the token plugin isn't here. Fix it rather than use another."""


def find_ytdlp() -> str:
    """The processor venv's yt-dlp, checked for its token plugin and generator.
    Never the one on PATH: that depends on whether the venv was activated."""
    ytdlp = PROCESSOR_DIR / "venv" / "bin" / "yt-dlp"
    plugin = list((PROCESSOR_DIR / "venv").glob(
        "lib/python3*/site-packages/yt_dlp_plugins/extractor/getpot_bgutil*.py"))
    missing = [what for what, there in (
        (f"yt-dlp in the processor venv ({ytdlp})", ytdlp.exists()),
        ("its PO token plugin (bgutil-ytdlp-pot-provider)", bool(plugin)),
        (f"the token generator ({TOKEN_SCRIPT})", TOKEN_SCRIPT.exists()),
    ) if not there]
    if missing:
        raise SetupProblem(
            "Not asking YouTube for audio without " + " or ".join(missing) + ". "
            "See transcript-cleaner/processor/WORKFLOW.md, 'yt-dlp maintenance'.")
    return str(ytdlp)


def is_refusal(output: str) -> bool:
    """True when yt-dlp's output is YouTube turning us away, not an ordinary failure."""
    return bool(_REFUSED_RE.search(output or ""))


def _refusal_file() -> Path:
    return CACHE_DIR / "refused.json"


def record_refusal(video_id: str, now: Optional[float] = None) -> YouTubeRefused:
    """Write the refusal down and return the exception to raise."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _refusal_file().write_text(json.dumps({"at": now or time.time(), "video_id": video_id}) + "\n")
    return _refused(now or time.time(), "YouTube asked for proof that we aren't a bot")


def _refused(at: float, why: str) -> YouTubeRefused:
    until = datetime.fromtimestamp(at) + timedelta(days=COOLDOWN_DAYS)
    return YouTubeRefused(
        f"{why}. Not asking again until {until:%Y-%m-%d %H:%M} (kept in {_refusal_file()})")


def check_cooldown(now: Optional[float] = None) -> None:
    """Raise YouTubeRefused, without asking YouTube, while a refusal is recent."""
    try:
        at = float(json.loads(_refusal_file().read_text())["at"])
    except FileNotFoundError:
        return
    except (ValueError, KeyError, TypeError):
        at = _refusal_file().stat().st_mtime  # unreadable, but it was written for a reason
    if (now or time.time()) < at + COOLDOWN_DAYS * 86400:
        raise _refused(at, f"YouTube refused us on {datetime.fromtimestamp(at):%Y-%m-%d}")


def _info_file(video_id: str) -> Path:
    return CACHE_DIR / f"{video_id}.info.json"


def _expires_at(info: dict, saved_at: float) -> float:
    """When the first of a video's stream addresses stops working."""
    stamps = [int(s) for f in info.get("formats") or []
              for s in _EXPIRE_RE.findall(f.get("url") or "")]
    return min(stamps) if stamps else saved_at + UNDATED_LIFE_SECONDS


def forget(video_id: str) -> None:
    """Drop a saved lookup, so that the next one asks YouTube."""
    _info_file(video_id).unlink(missing_ok=True)


def lookup(video_id: str) -> str:
    """
    Path to what yt-dlp knows about a video, for its --load-info-json. Asks YouTube
    only when there is no saved answer that still works.

    Raises YouTubeRefused, SetupProblem, or RuntimeError when the lookup failed.
    """
    check_cooldown()  # first: a refusal stops the saved addresses being used too
    path = _info_file(video_id)
    if path.exists():
        try:
            info = json.loads(path.read_text())
            if time.time() < _expires_at(info, path.stat().st_mtime) - EXPIRY_MARGIN_SECONDS:
                return str(path)
        except ValueError:
            pass
        forget(video_id)

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    for old in CACHE_DIR.glob("*.info.json"):
        if old.stat().st_mtime < time.time() - 86400:
            old.unlink(missing_ok=True)

    cmd = [find_ytdlp(), "--skip-download", "--no-playlist", "--write-info-json",
           "-o", str(CACHE_DIR / "%(id)s"), f"https://www.youtube.com/watch?v={video_id}"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                              timeout=LOOKUP_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"yt-dlp took over {LOOKUP_TIMEOUT_SECONDS}s to look up {video_id}") from e
    if is_refusal(done.stderr):
        forget(video_id)
        raise record_refusal(video_id)
    if done.returncode != 0 or not path.exists():
        tail = "\n".join((done.stderr or "").strip().splitlines()[-4:])
        raise RuntimeError(f"yt-dlp could not look up {video_id}:\n{tail}")

    # When a saved lookup fails, yt-dlp quietly looks the video up again from this
    # address. Without it the failure comes back to us, and we decide.
    info = json.loads(path.read_text())
    info.pop("webpage_url", None)
    path.write_text(json.dumps(info))
    os.chmod(path, 0o600)
    return str(path)


def stream_url(video_id: str, formats: list[str]) -> tuple[Optional[str], Optional[str]]:
    """(address, format) of the first of `formats` (yt-dlp selectors) the video has,
    from one lookup, or (None, None)."""
    info = lookup(video_id)
    for fmt in formats:
        try:
            done = subprocess.run(
                [find_ytdlp(), "-q", "--no-warnings", "-g", "-f", fmt, "--load-info-json", info],
                capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            continue
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip().splitlines()[-1].strip(), fmt
    return None, None
