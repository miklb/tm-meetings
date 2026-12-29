#!/usr/bin/env bash
#
# archive-meeting.sh — End-to-end pipeline for a single Tampa City Council
# meeting transcript: scrape → capitalize → video → rebuild DB → rebuild site.
#
# Usage:
#   npm run archive -- <date> [options]           (from project root)
#   ./pipeline/archive-meeting.sh <date> [options]
#   ./pipeline/archive-meeting.sh <transcript_pkey> <date> [options]
#
# Examples:
#   # Process by date (auto-discovers pkey from tampagov)
#   npm run archive -- 2025-11-13
#
#   # Process a known transcript pkey
#   ./pipeline/archive-meeting.sh 2645 2025-11-13
#
#   # Skip video processing (no YouTube key, or no video yet)
#   npm run archive -- 2025-11-13 --skip-video
#
#   # Override meeting type detection
#   npm run archive -- 2025-11-13 --meeting-type CRA
#
#   # Skip the site rebuild step
#   npm run archive -- 2025-11-13 --skip-site
#
#   # Skip the post-meeting agenda re-check (Step 0: re-scrape → mirror →
#   # reconcile → markdown, then report late-added / unmirrored documents)
#   npm run archive -- 2025-11-13 --skip-agenda
#
#   # Dry run — show what would be done without executing
#   npm run archive -- 2025-11-13 --dry-run
#
#   # Skip the git sync (fast-forward from origin first; commit "data(archive): M/D/YY meeting"
#   # + push at the end — see pipeline/git-sync.sh)
#   npm run archive -- 2025-11-13 --no-sync
#
# Prerequisites:
#   - Python venv at transcript-cleaner/processor/venv/ with deps installed
#   - Node.js with better-sqlite3 available
#   - YOUTUBE_API_KEY env var set (for video step)
#   - Entity databases built (run pipeline/rebuild-entities.sh if needed)

set -euo pipefail

# ── Paths ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROCESSOR_DIR="$PROJECT_ROOT/transcript-cleaner/processor"
VENV_PYTHON="$PROCESSOR_DIR/venv/bin/python"
SITE_DIR="$PROJECT_ROOT/site"

# Transcript data directories (relative to PROCESSOR_DIR)
RAW_DIR="$PROCESSOR_DIR/data/transcripts"
PROCESSED_DIR="$PROCESSOR_DIR/data/processed"

# ── Defaults ───────────────────────────────────────────────────────────────────
SKIP_VIDEO=false
SKIP_SITE=false
SKIP_VERIFY=false
SKIP_AGENDA=false
DRY_RUN=false
SYNC=true
MEETING_TYPE=""
LOOKUP_PAGES=1
REFUSED_NOTE="YouTube refused the audio"

# shellcheck source=git-sync.sh
. "$SCRIPT_DIR/git-sync.sh"

# ── Parse args ─────────────────────────────────────────────────────────────────
if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <date> [options]"
    echo "       $0 <transcript_pkey> <date> [options]"
    echo ""
    echo "Options:"
    echo "  --skip-video       Skip YouTube video matching / Whisper offset"
    echo "  --skip-verify      Skip the empirical offset verification gate (Step 3b)"
    echo "  --skip-site        Skip DB rebuild and Eleventy build"
    echo "  --skip-agenda      Skip the post-meeting agenda re-check (late docs / mirror audit)"
    echo "  --meeting-type T   Override meeting type (CRA, workshop, evening, regular)"
    echo "  --pages N          Transcript index pages to search for the date (default: 1;"
    echo "                     use more for older meetings, e.g. 8 reaches back ~1 year)"
    echo "  --dry-run          Show what would be done without executing"
    echo "  --no-sync          Skip the git fast-forward first and the commit + push at the end"
    exit 1
fi

# Detect whether first arg is a date (YYYY-MM-DD) or a numeric pkey
if [[ "$1" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
    # Date-only mode — look up the pkey automatically
    DATE="$1"
    PKEY=""
    shift
else
    # Legacy mode — explicit pkey + date
    PKEY="$1"
    if [[ $# -lt 2 ]]; then
        echo "ERROR: When passing a pkey, you must also specify a date."
        echo "Usage: $0 <date> [options]"
        exit 1
    fi
    DATE="$2"
    shift 2
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-video)  SKIP_VIDEO=true; shift ;;
        --skip-verify) SKIP_VERIFY=true; shift ;;
        --skip-site)   SKIP_SITE=true; shift ;;
        --skip-agenda) SKIP_AGENDA=true; shift ;;
        --dry-run)     DRY_RUN=true; shift ;;
        --no-sync)     SYNC=false; shift ;;
        --meeting-type) MEETING_TYPE="$2"; shift 2 ;;
        --pages)       LOOKUP_PAGES="$2"; shift 2 ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

# ── Helpers ────────────────────────────────────────────────────────────────────
step() {
    local num="$1"; shift
    echo ""
    echo "════════════════════════════════════════════════════════════"
    echo "  Step $num: $*"
    echo "════════════════════════════════════════════════════════════"
}

run() {
    if $DRY_RUN; then
        echo "[dry-run] $*"
    else
        "$@"
    fi
}

# Meetings whose links still wait for audio, this run's or an earlier one's.
list_unmeasured() {
    local waiting mapping
    waiting=$(grep -l "\"note\": \"$REFUSED_NOTE\"" "$PROCESSOR_DIR"/data/video_mapping_*.json 2>/dev/null) || return 0
    echo "Video links not checked, because YouTube refused the audio. To check them,"
    echo "a few days on:"
    while IFS= read -r mapping; do
        sed -n 's/^  "meeting_date": "\(.*\)",*$/  npm run archive -- \1/p' "$mapping"
    done <<< "$waiting" | sort -u
    echo ""
}

elapsed() {
    local start="$1"
    local end
    end=$(date +%s)
    echo "$(( end - start ))s"
}

# ── Validation ─────────────────────────────────────────────────────────────────
if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "ERROR: Python venv not found at $VENV_PYTHON"
    echo "Set up with: cd $PROCESSOR_DIR && python3 -m venv venv && venv/bin/pip install -r requirements.txt"
    exit 1
fi

if ! command -v node &>/dev/null; then
    echo "ERROR: node not found. Install Node.js first."
    exit 1
fi

# ── Git sync: start from origin's latest ──────────────────────────────────────
# The run's commit must land on top of the nightly scrape, not beside it. The
# per-pkey recursion below passes --no-sync so this runs once per invocation.
git_sync_start

# ── Resolve pkey from date if needed ───────────────────────────────────────────
# ── Step 0: Agenda final check (date mode only — runs once per date) ──────────
# Catches documents the clerk attached after the last weekday agenda run, so
# the DB/site rebuild below and the tm-static post reflect the final agenda.
# Legacy pkey+date invocations (including the per-pkey recursion for
# multi-transcript dates) skip this so it never runs twice.
if [[ -z "$PKEY" ]]; then
    if $SKIP_AGENDA; then
        step 0 "Agenda final check — SKIPPED (--skip-agenda)"
    else
        step 0 "Agenda final check (re-scrape → mirror → reconcile → markdown)"
        STEP_START=$(date +%s)
        # SYNC=false reaches process-agenda.sh through agenda-final-check.sh's
        # environment: the agenda files are committed with the archive at the end.
        AGENDA_ARGS=("$DATE")
        $DRY_RUN && AGENDA_ARGS+=("--dry-run")
        if ! SYNC=false bash "$PROJECT_ROOT/pipeline/agenda-final-check.sh" "${AGENDA_ARGS[@]}"; then
            echo "WARNING: agenda final check failed — continuing with transcript archive."
            echo "         Re-run by hand: ./pipeline/agenda-final-check.sh $DATE"
        fi
        echo "Done ($(elapsed "$STEP_START"))"
    fi
fi

if [[ -z "$PKEY" ]]; then
    echo "Looking up transcript pkey for $DATE..."
    LOOKUP_ERR_FILE=$(mktemp)
    PKEYS=$("$VENV_PYTHON" "$PROJECT_ROOT/pipeline/transcript_lookup.py" --date "$DATE" --pkey-only --pages "$LOOKUP_PAGES" 2>"$LOOKUP_ERR_FILE")
    PKEY_COUNT=$(echo "$PKEYS" | grep -c . || true)

    if [[ "$PKEY_COUNT" -eq 0 ]] || [[ -z "$PKEYS" ]]; then
        echo "ERROR: No transcript found for date $DATE on tampagov.net."
        if [[ -s "$LOOKUP_ERR_FILE" ]]; then
            echo "transcript_lookup.py stderr:"
            sed 's/^/  /' "$LOOKUP_ERR_FILE"
        fi
        rm -f "$LOOKUP_ERR_FILE"
        echo "Try: python3 pipeline/transcript_lookup.py --date $DATE"
        exit 1
    elif [[ "$PKEY_COUNT" -eq 1 ]]; then
        rm -f "$LOOKUP_ERR_FILE"
        PKEY="$PKEYS"
        echo "  Found pkey: $PKEY"
    else
        rm -f "$LOOKUP_ERR_FILE"
        echo "Multiple transcripts found for $DATE — processing all $PKEY_COUNT"
        "$VENV_PYTHON" "$PROJECT_ROOT/pipeline/transcript_lookup.py" --date "$DATE" 2>/dev/null
        echo ""

        # Process each pkey with --skip-site and --no-sync (one commit + push
        # for the whole date at the end), then do one rebuild at the end
        MULTI_FAILURES=0
        ALL_PKEYS=()
        while IFS= read -r MULTI_PKEY; do
            echo ""
            echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            echo "  Processing pkey $MULTI_PKEY ($DATE)"
            echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            ALL_PKEYS+=("$MULTI_PKEY")
            MULTI_ARGS=("$MULTI_PKEY" "$DATE" "--skip-site" "--no-sync")
            $SKIP_VIDEO && MULTI_ARGS+=("--skip-video")
            $SKIP_VERIFY && MULTI_ARGS+=("--skip-verify")
            [[ -n "$MEETING_TYPE" ]] && MULTI_ARGS+=("--meeting-type" "$MEETING_TYPE")
            $DRY_RUN && MULTI_ARGS+=("--dry-run")

            # </dev/null: the child must not inherit the here-string on stdin,
            # or a step that reads stdin swallows the remaining pkeys (bit us 9/15/26:
            # 2701 silently skipped after 2703, exit 0).
            if ! bash "$0" "${MULTI_ARGS[@]}" </dev/null; then
                echo "FAILED: pkey=$MULTI_PKEY"
                (( MULTI_FAILURES++ )) || true
            fi
        done <<< "$PKEYS"

        # Single site rebuild at the end (unless --skip-site)
        if ! $SKIP_SITE; then
            step 4 "Rebuild SQLite database (combined)"
            ( cd "$PROJECT_ROOT" && run node scripts/build-db.js )
            step 5 "Rebuild Eleventy site (combined)"
            ( cd "$SITE_DIR" && run npx @11ty/eleventy )
        fi

        if [[ "$MULTI_FAILURES" -gt 0 ]]; then
            echo "WARNING: $MULTI_FAILURES meeting(s) failed."
            echo "         Output is left uncommitted. When fixed: git add <files> && git commit && git push"
            exit 1
        fi
        echo ""
        list_unmeasured
        git_sync_finish_archive "$DATE" "${ALL_PKEYS[@]}"
        exit 0
    fi
fi

# ── File paths ─────────────────────────────────────────────────────────────────
RAW_FILE="$RAW_DIR/transcript_${PKEY}_${DATE}.json"
PROCESSED_FILE="$PROCESSED_DIR/processed_transcript_${PKEY}_${DATE}.json"

# ══════════════════════════════════════════════════════════════════════════════
#  Pipeline
# ══════════════════════════════════════════════════════════════════════════════
PIPELINE_START=$(date +%s)
echo "Pipeline: transcript $PKEY ($DATE)"
echo "  Project root:  $PROJECT_ROOT"
echo "  Processor dir: $PROCESSOR_DIR"
echo "  Skip video:    $SKIP_VIDEO"
echo "  Skip site:     $SKIP_SITE"
echo "  Skip agenda:   $SKIP_AGENDA"
echo "  Dry run:       $DRY_RUN"
[[ -n "$MEETING_TYPE" ]] && echo "  Meeting type:  $MEETING_TYPE" || true

# ── Step 1: Scrape transcript ──────────────────────────────────────────────────
step 1 "Scrape transcript (pkey=$PKEY)"

if [[ -f "$RAW_FILE" ]]; then
    echo "Already exists: $RAW_FILE — skipping scrape."
else
    STEP_START=$(date +%s)
    (
        cd "$PROCESSOR_DIR"
        run "$VENV_PYTHON" src/scraper.py "$PKEY" "$DATE"
    )
    echo "Done ($(elapsed "$STEP_START"))"
fi

# Verify raw file exists
if ! $DRY_RUN && [[ ! -f "$RAW_FILE" ]]; then
    echo "ERROR: Expected raw transcript not found: $RAW_FILE"
    exit 1
fi

# ── Step 2: Capitalize transcript ──────────────────────────────────────────────
step 2 "Capitalize transcript"

if [[ -f "$PROCESSED_FILE" ]]; then
    echo "Already exists: $PROCESSED_FILE — skipping capitalize."
else
    STEP_START=$(date +%s)
    echo "This typically takes about 10 seconds..."
    (
        cd "$PROCESSOR_DIR"
        run "$VENV_PYTHON" src/capitalize_transcript.py "$RAW_FILE" "$PROCESSED_FILE"
    )
    echo "Done ($(elapsed "$STEP_START"))"
fi

# Verify processed file exists
if ! $DRY_RUN && [[ ! -f "$PROCESSED_FILE" ]]; then
    echo "ERROR: Expected processed transcript not found: $PROCESSED_FILE"
    exit 1
fi

AUDIO_REFUSED=false

# ── Step 3: Video pipeline (YouTube + Whisper + gap detection) ─────────────────
if $SKIP_VIDEO; then
    step 3 "Video pipeline — SKIPPED (--skip-video)"
else
    step 3 "Video pipeline (YouTube search → Whisper offset → gap detection)"

    if [[ -z "${YOUTUBE_API_KEY:-}" ]]; then
        echo "WARNING: YOUTUBE_API_KEY not set. Video step will likely fail."
        echo "Set it with: export YOUTUBE_API_KEY=your-key"
        echo "Or pass --skip-video to skip this step."
    fi

    VIDEO_ARGS=("$PKEY" "$DATE")
    if [[ -n "$MEETING_TYPE" ]]; then
        VIDEO_ARGS+=("--meeting-type" "$MEETING_TYPE")
    fi

    STEP_START=$(date +%s)
    VIDEO_RC=0
    (
        cd "$PROCESSOR_DIR" &&
        run "$VENV_PYTHON" scripts/build/process_video.py "${VIDEO_ARGS[@]}"
    ) || VIDEO_RC=$?
    # 3: YouTube refused the audio. The transcript goes out anyway (Step 3b).
    if [[ $VIDEO_RC -eq 3 ]]; then
        AUDIO_REFUSED=true
    elif [[ $VIDEO_RC -ne 0 ]]; then
        exit "$VIDEO_RC"
    fi
    echo "Done ($(elapsed "$STEP_START"))"
fi

# ── Step 3b: Verify offsets (structural audit + empirical audio check) ────────
# The Whisper matcher can lock onto the wrong phrase and save a confidently
# wrong offset (2026-08-26: seven archived meetings were off by 2–140 min).
# Check its output before it reaches the DB: check-video-drift.py listens near
# the end of each video for a slip; audit-video-offsets.py catches
# overshoot / missing part boundaries; verify-offset.py transcribes a
# mid-meeting window and measures actual drift for every video part.
# The verdict is recorded in the mapping file (verification.status) so that
# build-db.js skips a failed meeting's videos even if the DB is rebuilt later
# by some other run; the matcher clears the record when it saves a new offset.
#
# When YouTube refuses the audio (exit 3 from any of these) that is no reason to
# hold back the transcript. If the audit passes, the videos go out too, recorded as
# skipped with a note; if it doesn't, they stay off and the transcript goes alone.
# Archiving the same date again later measures them.
if $SKIP_VIDEO; then
    step 3b "Verify offsets — SKIPPED"
elif $SKIP_VERIFY; then
    step 3b "Verify offsets — SKIPPED (--skip-verify; recorded as unverified)"
    run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/record-offset-verification.py" --tid "$PKEY" --status skipped
else
    step 3b "Verify offsets (audit + empirical drift check)"
    STEP_START=$(date +%s)
    AUDIT_RC=0
    VERIFY_RC=0
    # One short listen near the end of each video. If the offset no longer holds
    # there it finds where it stopped and saves a sync point, which the checks
    # below then measure against. Not being able to listen is only reported: the
    # start-time comparison and the mid-meeting listen are the gate.
    $AUDIO_REFUSED ||
        run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/check-video-drift.py" --tid "$PKEY" --late-first --write ||
        echo "WARNING: could not check the end of every video of $PKEY"
    run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/audit-video-offsets.py" --tid "$PKEY" --strict || AUDIT_RC=$?
    $AUDIO_REFUSED ||
        run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/verify-offset.py" --tid "$PKEY" --strict || VERIFY_RC=$?
    [[ $VERIFY_RC -eq 3 ]] && AUDIO_REFUSED=true
    echo "Done ($(elapsed "$STEP_START"))"
    if $AUDIO_REFUSED; then
        echo "WARNING: YouTube refused the audio for transcript $PKEY; its video links were not checked."
        STATUS=skipped
        [[ $AUDIT_RC -eq 0 ]] || STATUS=fail
        run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/record-offset-verification.py" \
            --tid "$PKEY" --status "$STATUS" --audit-rc "$AUDIT_RC" --note "$REFUSED_NOTE"
    elif [[ $AUDIT_RC -ne 0 || $VERIFY_RC -ne 0 ]]; then
        run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/record-offset-verification.py" \
            --tid "$PKEY" --status fail --audit-rc "$AUDIT_RC" --verify-rc "$VERIFY_RC"
        echo ""
        echo "ERROR: offset verification failed for transcript $PKEY — not rebuilding the DB/site."
        echo "  Recorded as verification.status=fail; build-db.js will import this meeting's"
        echo "  transcript but none of its videos until the offset is fixed and re-verified."
        echo "  Mapping:            $PROCESSOR_DIR/data/video_mapping_${PKEY}.json"
        echo "  Measure at a time:  $PROJECT_ROOT/scripts/verify-offset.py --tid $PKEY --at 11:05:00AM"
        echo "  Re-run the matcher: cd $PROCESSOR_DIR && venv/bin/python scripts/build/match_whisper_to_transcript.py <video_id> data/processed/processed_transcript_${PKEY}_*.json --video-mapping data/video_mapping_${PKEY}.json"
        echo "  Re-verify only:     $PROJECT_ROOT/scripts/verify-offset.py --tid $PKEY --strict && $PROJECT_ROOT/scripts/record-offset-verification.py --tid $PKEY --status pass"
        echo "  Bypass (not recommended): --skip-verify"
        exit 1
    fi
    $AUDIO_REFUSED || run "$VENV_PYTHON" "$PROJECT_ROOT/scripts/record-offset-verification.py" \
        --tid "$PKEY" --status pass --audit-rc "$AUDIT_RC" --verify-rc "$VERIFY_RC"
fi

# ── Step 4: Rebuild database ──────────────────────────────────────────────────
if $SKIP_SITE; then
    step 4 "Rebuild database — SKIPPED (--skip-site)"
else
    step 4 "Rebuild SQLite database"

    STEP_START=$(date +%s)
    (
        cd "$PROJECT_ROOT"
        run node scripts/build-db.js
    )
    echo "Done ($(elapsed "$STEP_START"))"
fi

# ── Step 5: Rebuild site ─────────────────────────────────────────────────────
if $SKIP_SITE; then
    step 5 "Rebuild site — SKIPPED (--skip-site)"
else
    step 5 "Rebuild Eleventy site"

    STEP_START=$(date +%s)
    (
        cd "$SITE_DIR"
        run npx @11ty/eleventy
    )
    echo "Done ($(elapsed "$STEP_START"))"
fi

# ── Summary ──────────────────────────────────────────────────────────────────
echo ""
echo "════════════════════════════════════════════════════════════"
echo "  Pipeline complete ($(elapsed "$PIPELINE_START") total)"
echo "════════════════════════════════════════════════════════════"
echo ""
echo "  Raw transcript:       $RAW_FILE"
echo "  Processed transcript: $PROCESSED_FILE"
if ! $SKIP_VIDEO; then
    VM="$PROCESSOR_DIR/data/video_mapping_${PKEY}.json"
    if [[ -f "$VM" ]]; then
        echo "  Video mapping:        $VM"
    fi
fi
if ! $SKIP_SITE; then
    echo "  Database:             $PROJECT_ROOT/data/meetings.db"
    echo "  Site output:          $SITE_DIR/_site/"
fi

# ── Git sync: commit + push what this run wrote ───────────────────────────────
echo ""
$SKIP_SITE || list_unmeasured
git_sync_finish_archive "$DATE" "$PKEY"
