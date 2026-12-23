#!/usr/bin/env python3
"""How the City's own agendas write each word: data/agenda_vocabulary.json.

Agendas are typed in mixed case, so they already say what is a name. This
counts every word and phrase in them; nothing guesses what is a person, a
place or a company.

  words      not an ordinary English word, and capitalized at least 95% of the
             time ("Azeele", "Gorrie", "Kokolakis")
  phrases    two to six capitalized words in a row that include such a word, in
             three or more agendas ("Tampa Convention Center"), and civic bodies
             in ten or more ("Planning Commission")
  lowercase  words the agendas often write lowercase ("stormwater", "rezone");
             the capitalizer will not let the tagger capitalize these

Usage (from transcript-cleaner/processor/):
    venv/bin/python scripts/build/build_agenda_vocabulary.py
"""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROCESSOR_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROCESSOR_DIR))

from src.word_list import is_ordinary  # noqa: E402

FIELDS = ('title', 'background', 'summaryText', 'location')
TOKEN = re.compile(r"[A-Za-z][A-Za-z'.&-]*[A-Za-z]|[A-Za-z]")
GLUE = {'of', 'the', 'de', 'la'}
NOT_FIRST = {'the', 'a', 'an', 'on', 'in', 'at', 'to', 'by', 'for', 'from', 'and', 'of', 'said', 'this'}
FIRST_OF = (['University', 'of'], ['Port', 'of'], ['Bank', 'of'], ['State', 'of'], ['Church', 'of'])
# "City Council", "Planning Commission", "Legal Department": names made only of
# ordinary words, recognized by their last word and by how many agendas use them
CIVIC_BODIES = {'council', 'commission', 'committee', 'board', 'agency', 'authority', 'department', 'coordination'}
NOT_IN_BODIES = {'said', 'whole', 'motion', 'other', 'chair', 'director', 'second', 'first', 'request', 'cra'}
# Nobody says these aloud, so a phrase holding one can never match speech
ABBREVIATIONS = {'Inc', 'LLC', 'LLP', 'Corp', 'Co', 'Dept', 'Svcs', 'Prof', 'St', 'Ave', 'Blvd', 'Rd', 'Dr',
                 'Plz', 'No', 'Hwy', 'Ln', 'Ct', 'CTPA', 'PA', 'N', 'S', 'E', 'W'}


def agenda_lines(agenda_dir: Path):
    """(agenda file name, line) for every distinct mixed-case line."""
    for path in sorted(agenda_dir.glob('meeting_*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            continue
        seen = set()
        for item in data.get('agendaItems', []):
            for field in FIELDS:
                for line in str(item.get(field) or '').replace('\u2019', "'").splitlines():
                    letters = [c for c in line if c.isalpha()]
                    # A line in capitals says nothing about which words are names
                    if line in seen or not letters or sum(c.isupper() for c in letters) > 0.6 * len(letters):
                        continue
                    seen.add(line)
                    yield path.name, line


def build(agenda_dir: Path, min_count: int = 2, min_phrase_agendas: int = 3) -> dict:
    forms = defaultdict(Counter)
    phrase_forms = defaultdict(Counter)
    phrase_agendas = defaultdict(set)
    agendas = set()
    lines = []
    for name, line in agenda_lines(agenda_dir):
        agendas.add(name)
        tokens = list(TOKEN.finditer(line))
        run = []
        for i, m in enumerate(tokens):
            word = re.sub(r"'s$", '', m.group())
            starts = i == 0 or re.search(r'[a-z)]{2}[.!?:]\s*$', line[:m.start()])
            if not starts:
                forms[word.lower()][word] += 1
            joined = run and line[tokens[i - 1].end():m.start()] == ' '
            if not joined:
                _close(run, phrase_forms, phrase_agendas, name)
                run = []
            if m.group()[0].isupper() or (run and m.group() in GLUE):
                run.append(m.group())
            else:
                _close(run, phrase_forms, phrase_agendas, name)
                run = []
        _close(run, phrase_forms, phrase_agendas, name)
        lines.append([m.group() for m in tokens])

    words, lowercase = {}, []
    for key, counts in forms.items():
        total = sum(counts.values())
        if counts.get(key, 0) >= 0.25 * total and total >= 3 and len(key) > 2:
            lowercase.append(key)
        if (len(key) < 3 or total < min_count or not re.fullmatch(r"[a-z]+", key)
                or is_ordinary(key) or counts.get(key, 0) > 0.05 * total):
            continue
        ranked = [w for w, _ in counts.most_common() if w != key]
        best = ranked[0]
        if best.isupper() and len(best) > 4:      # a stray heading: "HIMES"
            best = next((w for w in ranked if not w.isupper()), best.capitalize())
        words[key] = best

    candidates = {key for key in phrase_forms
                  if len(phrase_agendas[key]) >= min_phrase_agendas
                  and (any(w in words and not words[w].isupper() for w in re.findall(r"[a-z]+", key))
                       or key.split()[-1] in CIVIC_BODIES and len(phrase_agendas[key]) >= 10
                       and not set(key.split()) & NOT_IN_BODIES)}
    # How often each candidate appears, and how often not in capitals
    seen, lower_runs = Counter(), Counter()
    for line in lines:
        for i in range(len(line)):
            for n in range(2, 7):
                if i + n <= len(line):
                    key = ' '.join(line[i:i + n]).lower()
                    if key in candidates:
                        seen[key] += 1
                        if any(w.islower() and w not in GLUE for w in line[i:i + n]):
                            lower_runs[key] += 1
    phrases = {}
    for key in candidates:
        if lower_runs[key] <= 0.1 * seen[key]:
            phrases[key] = phrase_forms[key].most_common(1)[0][0]
    return {
        'source': f'{len(agendas)} agendas in agenda-scraper/data',
        'words': dict(sorted(words.items())),
        'phrases': dict(sorted(phrases.items())),
        'lowercase': sorted(lowercase),
    }


def _close(run, phrase_forms, phrase_agendas, agenda):
    """Record a finished run of capitalized words, without trailing glue."""
    while run and run[-1] in GLUE:
        run = run[:-1]
    while run and run[0].lower() in NOT_FIRST:
        run = run[1:]
    if (2 <= len(run) <= 6 and run[1] != 'of' or run[:2] in FIRST_OF) and not any(
            len(w) > 5 and w.isupper() or w.rstrip('.') in ABBREVIATIONS for w in run):
        phrase = ' '.join(run)
        phrase_forms[phrase.lower()][phrase] += 1
        phrase_agendas[phrase.lower()].add(agenda)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--agenda-dir', type=Path, default=PROCESSOR_DIR.parents[1] / 'agenda-scraper' / 'data')
    ap.add_argument('--output', type=Path, default=PROCESSOR_DIR / 'data' / 'agenda_vocabulary.json')
    args = ap.parse_args()
    vocabulary = build(args.agenda_dir)
    args.output.write_text(json.dumps(vocabulary, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f"✓ {vocabulary['source']}: {len(vocabulary['words'])} names, {len(vocabulary['phrases'])} phrases, "
          f"{len(vocabulary['lowercase'])} words kept lowercase -> {args.output}")


if __name__ == '__main__':
    main()
