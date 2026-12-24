#!/usr/bin/env python3
"""
Re-case every raw transcript: data/transcripts/*.json -> data/processed/*.json.

Nothing is downloaded and the City's text is untouched; only capitals change.
Each file is replaced in one step, so stopping partway leaves every transcript
whole, and --resume picks up where it stopped. It uses two cores (--threads).
To keep it out of the way of other work on a laptop, run it at low priority
(about an hour; `taskpolicy -b` is cooler still, and four times as slow):

    taskpolicy -c utility nice venv/bin/python reprocess_all_transcripts.py

Usage:
    venv/bin/python reprocess_all_transcripts.py              # all transcripts
    venv/bin/python reprocess_all_transcripts.py --year 2026  # one year
    venv/bin/python reprocess_all_transcripts.py --resume     # skip those done since the lists changed
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from src.capitalize_transcript import TranscriptCapitalizer, WordsChangedError

PROCESSOR_DIR = Path(__file__).resolve().parent
DATA_DIR = PROCESSOR_DIR / 'data'
# Anything newer than these is up to date
_INPUTS = [PROCESSOR_DIR / 'src' / 'capitalize_transcript.py', DATA_DIR / 'agenda_vocabulary.json',
           DATA_DIR / 'capitalization_config.json', DATA_DIR / 'roster_entities.json']


def output_for(raw: Path) -> Path:
    """The processed file for a raw one. A raw file saved without its date
    goes to the dated processed file for the same transcript, if there is one."""
    target = DATA_DIR / 'processed' / f'processed_{raw.name}'
    if 'unknown_date' in raw.name:
        number = re.match(r'transcript_(\d+)_', raw.name).group(1)
        dated = sorted((DATA_DIR / 'processed').glob(f'processed_transcript_{number}_20*.json'))
        if dated:
            return dated[0]
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--year', help='only transcripts from this year')
    parser.add_argument('--threads', type=int, default=2, help='cores the case tagger may use (default 2)')
    parser.add_argument('--no-tagger', action='store_true', help='lists only, without the case tagger')
    parser.add_argument('--resume', action='store_true', help='skip transcripts already re-cased')
    args = parser.parse_args()

    files = [f for f in sorted((DATA_DIR / 'transcripts').glob('transcript_*.json'))
             if re.match(r'transcript_\d+_', f.name) and (not args.year or f'_{args.year}-' in f.name)]
    if args.resume:
        newest = max(f.stat().st_mtime for f in _INPUTS)
        files = [f for f in files if not (output_for(f).exists() and output_for(f).stat().st_mtime > newest)]
    print(f"{len(files)} transcripts to re-case", flush=True)
    capitalizer = TranscriptCapitalizer(use_tagger=not args.no_tagger, threads=args.threads)

    failed, started = [], time.time()
    for n, raw in enumerate(files, 1):
        try:
            transcript = json.loads(raw.read_text(encoding='utf-8'))
            result = capitalizer.process_transcript(transcript)
        except (WordsChangedError, OSError, json.JSONDecodeError) as error:
            failed.append(raw.name)
            print(f"[{n}/{len(files)}] ✗ {raw.name}: {error}", flush=True)
            continue
        target = output_for(raw)
        partial = target.with_suffix('.partial')
        partial.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(partial, target)
        print(f"[{n}/{len(files)}] {target.name} ({len(result['segments'])} segments, "
              f"{time.time() - started:.0f}s so far)", flush=True)
    print(f"Done: {len(files) - len(failed)} re-cased, {len(failed)} failed {failed or ''}")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
