#!/usr/bin/env python3
"""Turn the City's ALL-CAPS transcripts into sentence case.

The text is lowercased, then capitals are put back in this order:

  1. Streets and phrases   "Gandy Boulevard", "Tampa Convention Center"
  2. Single words          I, acronyms, titles, months, then the name lists
  3. Sentence starts
  4. The case tagger       a small local model, allowed to add a capital only to
                           a word no list knows, or to one right beside a name

The lists, from most to least trusted, all in data/:
  roster_entities.json         people who spoke, from the transcripts' labels
  agenda_vocabulary.json       how the City's agendas write each word
  standard_entities.json       countries, states, holidays, history
  capitalization_config.json   acronyms, streets, neighborhoods, modern words
  the macOS dictionary         words it lists only as names (src/word_list.py)

Only the case of letters ever changes: capitalize_text raises
WordsChangedError rather than return different words.

Usage:
    python src/capitalize_transcript.py input.json output.json
"""

import json
import logging
import re
import sys
from pathlib import Path
from typing import Dict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import case_tagger  # noqa: E402
from src.word_list import dictionary_available, dictionary_names, is_ordinary  # noqa: E402

logger = logging.getLogger(__name__)

# Words that are both common English words AND acronyms in city council context.
# These need context to determine whether to uppercase.
_CONTEXT_SENSITIVE = frozenset({'it', 'us'})

# Next-word signals that 'it' is the IT acronym (Information Technology).
# In council speech, IT as an acronym is almost always followed by a noun
# describing a technical department or system.  Everything else defaults to
# the pronoun 'it', matching the user preference for lowercase bias.
_IT_ACRONYM_NEXT = frozenset({
    'department', 'dept', 'staff', 'team', 'director', 'manager',
    'systems', 'system', 'infrastructure', 'services', 'service',
    'support', 'budget', 'office', 'division', 'personnel',
})

# Determiners that signal "us" is the country abbreviation US, not the pronoun.
# In council speech, country references almost exclusively appear as "the US".
_US_COUNTRY_PREV = frozenset({'the'})

# Role/title words that get harvested from multi-word names like "Chair Clendenin"
# or "Board Member Maniscalco".  They must never be treated as surnames on their
# own, or single-word lookup would capitalize every "board"/"chair"/"member".
_NON_SURNAME_WORDS = frozenset({
    'chair', 'vice', 'board', 'member', 'mayor', 'council', 'councilman',
    'councilwoman', 'commissioner', 'director', 'attorney', 'officer',
    'captain', 'chief', 'reverend', 'doctor', 'judge', 'president',
    'secretary', 'treasurer', 'clerk', 'sergeant', 'lieutenant', 'grant',
})

# Month names that are also common English words ("may"/"march"/"august").
# Only capitalize these when they appear in a date-like context.
_AMBIGUOUS_MONTHS = frozenset({'may', 'march', 'august'})

# Tokens preceding an ambiguous month that signal a real date reference.
# Derived from the raw transcripts (2,958 "MAY"s): the date uses sit after
# in/on/until/…; the modal sits after a pronoun ("I may", "you may", "that
# may"). "this" is deliberately absent — "this may be" outnumbers "this May".
_MONTH_CONTEXT_PREV = frozenset({
    'in', 'on', 'by', 'since', 'until', 'of', 'through', 'before', 'after',
    'early', 'late', 'mid', 'last', 'next',
})
# Tokens that follow the modal "may", never the month (top "MAY <next>"
# counts in the corpus: be 500, have 285, not 255, need 175, want 45, …).
_MONTH_NOT_NEXT = frozenset({
    'be', 'have', 'not', 'need', 'want', 'also', 'know', 'come', 'ask',
    'remember', 'exist', 'only', 'get', 'go', 'say', 'see', 'do', 'make',
    'take', 'find', 'give', 'think', 'feel', 'seem', 'look', 'help', 'still',
    'never', 'just', 'even', 'well', 'actually', 'already', 'very', 'or',
    'and', 'i', 'you', 'he', 'she', 'it', 'they', 'as', 'if', 'sound', 'recall',
})
# Courtesy titles: always capitalized, and never end a sentence when
# abbreviated ("Ms. Bennett" is one name, not two sentences).
_TITLE_ABBREVS = frozenset({'mr', 'ms', 'mrs', 'dr', 'miss'})
# Role words that are capitalized when they directly precede a known name.
_ROLE_TITLES = frozenset({
    'councilman', 'councilwoman', 'councilmember', 'chairman', 'chairwoman',
    'chair', 'mayor', 'commissioner', 'senator', 'representative', 'judge',
    'pastor', 'reverend', 'father', 'sister', 'brother', 'bishop', 'rabbi',
    'chief', 'captain', 'lieutenant', 'sergeant', 'officer', 'detective',
    'doctor', 'professor', 'dean', 'president', 'governor', 'secretary',
    'attorney', 'director', 'administrator', 'coach', 'madam', 'sir',
})
_DIRECTIONS = frozenset({'north', 'south', 'east', 'west', 'n', 's', 'e', 'w'})
# Abbreviations whose trailing period is not a sentence boundary.
_NO_BOUNDARY_ABBREVS = frozenset({
    'mr', 'ms', 'mrs', 'dr', 'jr', 'sr', 'st', 'ave', 'blvd', 'vs', 'etc',
    'e.g', 'i.e', 'inc', 'no', 'a.m', 'p.m', 'llc', 'ph.d', 'ft', 'sq', 'mt',
    'rev', 'sgt', 'lt', 'capt', 'sen', 'rep', 'gov', 'dept',
})
# Words that never form part of a street name (so "walk across the street"
# is left alone). Applied to the name words in front of a street suffix.
_STREET_STOP = frozenset({
    'the', 'a', 'an', 'on', 'at', 'to', 'from', 'by', 'of', 'in', 'for', 'and',
    'or', 'with', 'about', 'across', 'down', 'up', 'along', 'this', 'that',
    'these', 'those', 'our', 'your', 'my', 'their', 'his', 'her', 'its',
    'same', 'whole', 'entire', 'next', 'other', 'every', 'each', 'one', 'any',
    'some', 'all', 'both', 'main', 'side', 'dead', 'end', 'two', 'wrong',
    'right', 'left', 'is', 'was', 'be', 'it', 'we', 'you', 'they', 'i',
    'went', 'go', 'going', 'walk', 'walking', 'drive', 'driving', 'live',
    'living', 'lives', 'lived', 'work', 'working', 'here', 'there', 'over',
    'near', 'around', 'off', 'into', 'onto', 'through', 'just', 'not', 'no',
    'what', 'which', 'where', 'when', 'have', 'has', 'had', 'get', 'got',
    'new', 'old', 'big', 'little', 'small', 'busy', 'quiet', 'residential',
    'public', 'private', 'city', 'county', 'state', 'local', 'first',
})

# Titles/roles that, when they precede a surname, signal name use rather than
# the everyday word. Used to capitalize ambiguous common-word surnames like
# "Young" ("councilwoman young" -> "councilwoman Young"; "young people" stays).
_NAME_TITLE_PREV = frozenset({
    'councilman', 'councilwoman', 'councilmember', 'councilperson', 'council',
    'member', 'chair', 'chairman', 'chairwoman', 'chairperson', 'commissioner',
    'mr', 'mrs', 'ms', 'miss', 'dr', 'doctor', 'vice', 'mayor', 'attorney',
    'director', 'board', 'reverend', 'captain', 'president', 'representative',
    'senator', 'judge', 'officer',
})

_NAME_TITLE_PREV = _NAME_TITLE_PREV | _ROLE_TITLES
# Everyday words of council speech. The tagger capitalizes them freely; it is
# never followed on these, even beside a name.
_NOT_FROM_TAGGER = frozenset("""
    lord god father council member members board city county mayor chair staff department
    pledge allegiance chief director chaplain pastor attorney and we the that but what you so
    as to this they may it then is a which just program for because if general government
    governor president community with will when take property project ordinance opportunity
    office neighborhood have from councilwoman councilman committee commission commissioner
    code area amendment all agenda act administrator chairman clerk aye ayes item items number
    section budget review planning development district charter motion second or in on at of
    be are was were public please today year hearing workshop finance capital commercial state
    miss sir madam mr ms mrs dr vice mister yes no okay thank thanks good morning afternoon
    evening petition petitioner applicant order resolution file consent not our my your his
    her their its he she i me us them these those there here now very also only up down out
    by an did does do had has can could would should about after before over under
    """.split())
_TITLES_BEFORE_NAMES = _ROLE_TITLES - {'madam', 'sir', 'attorney', 'director', 'administrator',
                                       'father', 'sister', 'brother', 'coach', 'secretary'}
_STREET_WORDS = frozenset({'street', 'avenue', 'boulevard', 'drive', 'road', 'lane', 'highway', 'parkway'})
# Letters with periods: "u.s.", "d.o.t.", "f.a.r."
_DOTTED = re.compile(r"^(?:[a-z]\.)+[a-z]?$")
_DOTTED_LOWERCASE = frozenset({'a.m', 'p.m', 'i.e', 'e.g', 'a.k.a'})
_FT_PLACES = frozenset({'myers', 'lauderdale', 'pierce', 'worth', 'walton', 'brooke', 'homer', 'desoto'})


# Entity/config files live in the processor's data/ directory regardless of
# the caller's working directory.
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
# A token's leading punctuation, the word itself, and trailing punctuation
_WORD = re.compile(r'^([^\w]*)(.+?)([^\w]*)$')


def _case_name(word: str) -> str:
    """Capitalize an unknown name, keeping the Mc- intercaps ("mccaskill" ->
    "McCaskill"). Other intercaps forms come from the roster's own casing."""
    w = word.lower()
    if w.startswith('mc') and len(w) > 4 and w[2].isalpha():
        return 'Mc' + w[2].upper() + w[3:]
    return word[0].upper() + word[1:]


def _match_case(source: str, cased: str) -> str:
    """`source` with the capitals of `cased`. The characters are always the
    source's own, so a list entry written differently ("PhD" for "ph.d.") can
    lend its capitals but never its spelling."""
    want = [c for c in cased if c.isalnum()]
    have = [c for c in source if c.isalnum()]
    if [c.lower() for c in want] != [c.lower() for c in have]:
        return source
    it = iter(want)
    return ''.join(next(it) if c.isalnum() else c for c in source)


def same_words(before: str, after: str) -> bool:
    """True when two texts differ only in capitals and spacing."""
    return before.lower().split() == after.lower().split()


class WordsChangedError(ValueError):
    """The capitalizer returned different words than it was given."""


def _is_sentence_end(prev_word: str) -> bool:
    """True when the previous token closes a sentence.

    Looks at how the token *ends* (so "$1.5 million" is not a boundary) and
    ignores abbreviations that carry a period ("Ms. Bennett", "a.m.")."""
    w = prev_word.rstrip('"\')]')
    if not w or w[-1] not in '.!?':
        return False
    core = w.rstrip('.!?').lower()
    if core in _NO_BOUNDARY_ABBREVS or core in _TITLE_ABBREVS:
        return False
    if '.' in core and _DOTTED.match(core.lstrip('"\'([')):      # "the U.S. and"
        return False
    return True


def _prune_standard_entities(standard_data: dict, keep: set):
    """Standard entities minus single common words.

    The source lists are wholesale downloads (countries, religious terms,
    historical figures…) and carry ordinary words: "Mass", "Black", "Chad",
    "Grant", "Lee". Capitalizing those everywhere is worse than missing the
    rare proper use, so any single-word entry whose lowercase form is a
    dictionary word is dropped. Months and US states are exempt (the
    ambiguous months are gated separately by context). Returns
    (kept_entities, dropped_entities)."""
    exempt = {'days_months', 'us_states'}
    kept, dropped = set(), set()
    categories = standard_data.get('entities') or {}
    if isinstance(categories, dict) and categories:
        items = [(cat, e) for cat, lst in categories.items() for e in lst]
    else:
        items = [('all', e) for e in standard_data.get('all_entities', [])]
    for cat, e in items:
        single = ' ' not in e and '-' not in e
        if (single and cat not in exempt and is_ordinary(e.lower())
                and e.lower() not in keep):
            dropped.add(e)
        else:
            kept.add(e)
    # all_entities can hold entries the categorized lists do not
    for e in standard_data.get('all_entities', []):
        if e not in kept and e not in dropped:
            single = ' ' not in e and '-' not in e
            if single and is_ordinary(e.lower()) and e.lower() not in keep:
                dropped.add(e)
            else:
                kept.add(e)
    return kept, dropped


def _load_config(config_file: str = str(_DATA_DIR / "capitalization_config.json")) -> dict:
    """Load acronyms, neighborhoods, and street suffixes from config file."""
    config_path = Path(config_file)
    if config_path.exists():
        with open(config_path, 'r') as f:
            return json.load(f)
    # Fallback defaults if config file is missing
    return {"acronyms": ["i"], "neighborhoods": [], "street_suffixes": []}


class TranscriptCapitalizer:
    def __init__(self,
                 standard_entities_file: str = str(_DATA_DIR / "standard_entities.json"),
                 vocabulary_file: str = str(_DATA_DIR / "agenda_vocabulary.json"),
                 config_file: str = str(_DATA_DIR / "capitalization_config.json"),
                 roster_file: str = str(_DATA_DIR / "roster_entities.json"),
                 use_tagger: bool = True, threads: int = 2):
        config = _load_config(config_file)
        self.acronyms = set(config.get('acronyms', []))
        self.neighborhoods = set(config.get('neighborhoods', []))
        self.street_suffixes = set(config.get('street_suffixes', []))
        self.streets = set(w.lower() for w in config.get('streets', []))
        self.skip_words = set(config.get('skip_words', []))
        # Surnames that are dictionary words but should still capitalize alone
        self.name_allowlist = set(w.lower() for w in config.get('name_allowlist', []))

        with open(standard_entities_file, encoding='utf-8') as f:
            standard = json.load(f)
        self._always_lower = set(w.lower() for w in standard['special_rules'].get('always_lowercase', []))
        self._always_upper = set(w.lower() for w in standard['special_rules'].get('always_uppercase', []))
        entities, _ = _prune_standard_entities(standard, self.name_allowlist)
        self.standard_lookup = {e.lower(): e for e in entities}

        with open(vocabulary_file, encoding='utf-8') as f:
            vocabulary = json.load(f)
        self.agenda_words = vocabulary['words']
        self._agendas_lowercase = set(vocabulary['lowercase'])

        with open(roster_file, encoding='utf-8') as f:
            self.roster = json.load(f)['full_names']
        # known_surnames capitalize anywhere. context_surnames are ordinary
        # words too ("Young", "Dock"), so they need a title in front:
        # "councilwoman Young", but "young people".
        self.known_surnames, self.context_surnames = {}, {}
        for proper in self.roster.values():
            tokens = proper.split()
            self._register_name(tokens[0], surname=False)
            for part in {tokens[-1], *tokens[-1].split('-')}:
                self._register_name(part, surname=True)

        self._build_phrases({**vocabulary['phrases'],
                             **{name.lower(): name for name in config.get('civic_names', [])}})
        self._build_street_patterns()

        self.tagger = None
        if use_tagger and case_tagger.available():
            self.tagger = case_tagger.CaseTagger(threads=threads)
        elif use_tagger:
            print("  ⚠ Case tagger model not found: names no list knows stay lowercase. "
                  "Fetch it once with: venv/bin/python -m src.case_tagger")
        print(f"✓ Capitalizer: {len(self.roster)} speakers, {len(self.agenda_words)} agenda names, "
              f"{len(self.phrases)} phrases, case tagger {'on' if self.tagger else 'off'}")

    def _register_name(self, token: str, surname: bool):
        t = token.lower().rstrip('.')
        if (len(t) < 3 or not t.isalpha() or t in _NON_SURNAME_WORDS or t in self.skip_words
                or t in self._always_lower or t in _AMBIGUOUS_MONTHS):
            return
        if t in self.name_allowlist or not is_ordinary(t):
            self.known_surnames[t] = token
        elif surname or t not in _NOT_FROM_TAGGER:      # "Pastor Sam", but never "attorney Will read"
            self.context_surnames[t] = token

    def _case_listed(self, word: str) -> str:
        """A word known to be part of a name, with the lists' own casing first."""
        low = word.lower()
        return self.known_surnames.get(low) or self.agenda_words.get(low) or _case_name(low)

    def _build_phrases(self, agenda_phrases: dict):
        """Every known name of two or more words, indexed by its first word."""
        self.phrases = {k: v for k, v in self.standard_lookup.items() if ' ' in v or '-' in v}
        self.phrases.update(agenda_phrases)
        for name in self.neighborhoods:
            words = name.split()
            if len(words) > 1:
                self.phrases[name] = ' '.join(
                    w if i and w in self._always_lower else self._case_listed(w) for i, w in enumerate(words))
        self.phrases.update(self.roster)
        self._phrases_by_first_word = {}
        for key in sorted(self.phrases, key=len, reverse=True):
            first = re.match(r"\w+", key)
            if first:
                pattern = re.compile(r'(?<![\w-])' + re.escape(key) + r"(?![\w-])", re.IGNORECASE)
                self._phrases_by_first_word.setdefault(first.group(), []).append((key, pattern, self.phrases[key]))

    def _build_street_patterns(self):
        # Street address pattern: optional house number, optional direction,
        # one to three name words, a street suffix. Whether a match is
        # capitalized is decided in _capitalize_street_match, which requires a
        # house number, a direction, or a name from the generated street list
        # — a bare "<word> street" ("across the street") is left alone.
        suffix_alts = '|'.join(re.escape(s) for s in sorted(self.street_suffixes, key=len, reverse=True))
        self.street_pattern = re.compile(
            r'(?<![$\d.,])\b(?:(\d+(?:st|nd|rd|th)?)\s+)?'
            r'((?:north|south|east|west|n|s|e|w)\.?\s+)?'
            r"((?:[a-z][a-z']*\s+){0,2}[a-z][a-z']*)\s+"
            r'(' + suffix_alts + r')\b',
            re.IGNORECASE
        )
        # Numbered streets: "7th avenue", "east 26th avenue"
        self.numbered_street_pattern = re.compile(
            r'\b(?:(?:north|south|east|west|n\.|s\.|e\.|w\.)\s+)?\d+(?:st|nd|rd|th)\s+(?:' + suffix_alts + r')\b',
            re.IGNORECASE
        )

    # ── One segment ───────────────────────────────────────────────────────

    def capitalize_text(self, text: str) -> str:
        """Sentence case for one passage. The words never change."""
        if not text or not text.strip():
            return text
        lowered = text.lower()
        lowered = self.street_pattern.sub(self._capitalize_street_match, lowered)
        lowered = self.numbered_street_pattern.sub(
            lambda m: re.sub(r'(?<!\S)[a-z]', lambda c: c.group().upper(), m.group()), lowered)
        lowered = self._capitalize_phrases(lowered)

        words = lowered.split()
        starts = [i == 0 or _is_sentence_end(words[i - 1]) for i in range(len(words))]
        # The lookups run first and the sentence-start rule only fills in, so a
        # name keeps its own casing ("McCray, you have the floor").
        cased = [self._capitalize_word(words, i, starts[i]) for i in range(len(words))]
        if self.tagger:
            cased = self._apply_tagger(words, cased, starts)

        result = ' '.join(cased)
        if not same_words(text, result):
            raise WordsChangedError(f"capitalizing changed the words: {text[:80]!r} -> {result[:80]!r}")
        return result

    def capitalize_speaker(self, label: str) -> str:
        """A speaker label. Every word of a name takes a capital, so someone
        speaking for the first time is not left as "Jane doe"."""
        proper = self.roster.get(label.strip().lower())
        if proper:
            return proper
        glue = self._always_lower | {'>>', '-'}
        return ' '.join(w if w.lower() in glue or not w[:1].islower() else _case_name(w)
                        for w in self.capitalize_text(label).split())

    def _capitalize_phrases(self, text: str) -> str:
        candidates = []
        for first in set(re.findall(r"\w+", text.lower())):
            candidates += self._phrases_by_first_word.get(first, ())
        lower = text.lower()
        for key, pattern, proper in sorted(candidates, key=lambda c: -len(c[0])):
            if key in lower:
                text = pattern.sub(proper, text)
        return text

    def _capitalize_word(self, words: list, i: int, sentence_start: bool) -> str:
        word = words[i]
        match = _WORD.match(word)
        lead, core, trail = match.groups() if match else ('', word, '')
        if core[:1].isupper():                   # cased with its phrase or street
            return word
        dotted = (core + trail).rstrip(',;:!?"\')')
        if _DOTTED.match(dotted) and '.' in dotted[:-1]:
            if dotted.rstrip('.') not in _DOTTED_LOWERCASE:
                return word.upper()
            return lead + core + trail if not sentence_start else lead + _case_name(core) + trail
        if core.endswith("'s") and _DOTTED.match(core[:-2]):
            return lead + core[:-2].upper() + "'s" + trail

        base, suffix = core, ''
        if len(core) > 2 and core.endswith("'s"):
            base, suffix = core[:-2], core[-2:]
        elif len(core) > 1 and core.endswith("'"):
            base, suffix = core[:-1], "'"
        clean = re.sub(r'[^\w-]', '', base)
        if not clean:
            return word

        def near(j):
            if 0 <= j < len(words):
                m = re.match(r"^[^\w]*([\w']+)[^\w]*$", words[j])
                return m.group(1).lower() if m else ''
            return ''

        # A role word in front of a name cased with its phrase: "Councilwoman Robin Lockett"
        if (clean in _TITLES_BEFORE_NAMES and not trail and not suffix and i + 1 < len(words)
                and words[i + 1][:1].isupper() and self._is_name(words[i + 1].split("'")[0])):
            return lead + core.capitalize()

        proper = self._proper_form(base, clean, near(i - 1), near(i + 1), near(i + 2), near(i - 2),
                                   abbreviated=trail.startswith('.'))
        if proper is None:
            proper = _case_name(base) if sentence_start else base
        return lead + _match_case(base, proper) + suffix + trail

    def _is_common_word_context_tokens(self, word: str, prev_word: str, next_word: str) -> bool:
        """Return True when a context-sensitive word (it/us) is a pronoun, not an acronym."""
        if word == 'it':
            # Only treat as IT acronym when followed by a tech/department noun.
            # Default to pronoun — matches preference for lowercase bias.
            if next_word not in _IT_ACRONYM_NEXT:
                return True
        elif word == 'us':
            # Treat as the pronoun unless preceded by a determiner like "the".
            # In council transcripts, bare "us" is almost always the pronoun;
            # the country abbreviation almost always appears as "the US".
            if prev_word not in _US_COUNTRY_PREV:
                return True
        return False

    def _capitalize_street_match(self, m) -> str:
        """Case one street-pattern match in place, or return it untouched.

        Only letters change case: every word stays where it was said. A house
        number or direction belongs to the street only when it sits right
        before the name ("1505 north florida avenue"). When other words come
        between them ("july 17 for the annual street", "west of yale street")
        only a listed street or neighborhood name is cased."""
        text, name_part, suffix = m.group(0), m.group(3), m.group(4)
        words = list(re.finditer(r"\S+", name_part))
        first = 0
        while first < len(words) and words[first].group().lower() in _STREET_STOP:
            first += 1
        if first == len(words) or words[-1].group().lower() in _STREET_STOP:
            return text
        # A direction the pattern took as part of the name ("on east kennedy")
        inner_direction = (len(words) - first > 1
                           and words[first].group().lower().rstrip('.') in _DIRECTIONS)
        name_from = first + 1 if inner_direction else first
        # The longest trailing run of words that is a listed name
        listed_from = next((k for k in range(name_from, len(words))
                            if ' '.join(w.group().lower() for w in words[k:]) in self.streets
                            or ' '.join(w.group().lower() for w in words[k:]) in self.neighborhoods),
                           None)
        addressed = first == 0 and bool(m.group(1) or m.group(2))
        if listed_from is not None:
            start = listed_from
        elif addressed or inner_direction:
            start = name_from
        else:
            return text

        chars = list(text)
        base = m.start(3) - m.start()

        def put(offset, cased):
            chars[offset:offset + len(cased)] = cased

        for w in words[start:]:
            put(base + w.start(), self._case_listed(w.group()))
        if inner_direction and start == name_from:
            put(base + words[first].start(), words[first].group().capitalize())
        if m.group(2) and start == 0:
            put(m.start(2) - m.start(), m.group(2).capitalize())
        put(m.start(4) - m.start(), suffix.capitalize())
        return ''.join(chars)

    def _name_like(self, tok: str) -> bool:
        """A token that reads as a personal name: a known name, or a word
        that is not ordinary English."""
        if not tok or not tok.isalpha():
            return False
        if tok in self.known_surnames or tok in self.context_surnames or tok in self.agenda_words:
            return True
        return dictionary_available() and not is_ordinary(tok)

    def _date_like(self, prev_tok: str, next_tok: str, next2_tok: str) -> bool:
        """Is an ambiguous month word ("may") being used as a date here?"""
        if re.match(r'^\d{1,4}(st|nd|rd|th)?$', next_tok):
            return True                       # "May 7", "March 26th"
        if re.match(r'^\d{4}$', prev_tok):
            return True                       # "2026 May"
        if next_tok == 'of' and re.match(r'^\d{4}$', next2_tok):
            return True                       # "May of 2025"
        return prev_tok in _MONTH_CONTEXT_PREV and next_tok not in _MONTH_NOT_NEXT

    def _proper_form(self, base_core: str, base_clean: str, prev_tok: str,
                     next_tok: str, next2_tok: str, prev2_tok: str, abbreviated: bool = False):
        """The cased form of one word, or None when nothing knows it (the
        caller then applies the sentence-start rule or leaves it lowercase).

        Order matters: fixed forms (I, acronyms, titles) first, then explicit
        lowercase/skip lists, then the entity lookups from most to least
        authoritative."""
        # "I" and its contractions (the apostrophe is stripped from base_clean)
        if base_clean == 'i':
            return 'I'
        if base_core.lower().startswith("i'") and len(base_core) <= 5:
            return 'I' + base_core[1:]

        # it/us: pronoun unless the context says IT department / the US
        if base_clean in _CONTEXT_SENSITIVE:
            if self._is_common_word_context_tokens(base_clean, prev_tok, next_tok):
                return None
            return base_core.upper()

        if base_clean in self.acronyms or base_clean in self._always_upper:
            return base_core.upper()

        # Acronym plurals: "cras" -> "CRAs". Never when the plural is itself
        # an ordinary word ("its") or the stem is context-sensitive.
        if (len(base_clean) > 2 and base_clean.endswith('s')
                and base_clean[:-1] in self.acronyms
                and base_clean[:-1] not in _CONTEXT_SENSITIVE
                and not is_ordinary(base_clean)):
            return base_core[:-1].upper() + 's'

        # "st. pete", "ft. myers", and the name after them
        if abbreviated and (base_clean == 'st' or base_clean == 'ft' and next_tok in _FT_PLACES):
            return base_core.capitalize()
        if ((prev_tok == 'st' and base_clean not in _NOT_FROM_TAGGER or prev_tok == 'ft' and base_clean in _FT_PLACES)
                and base_clean.isalpha() and base_clean not in self._always_lower):
            return self._case_listed(base_core)

        if base_clean in _TITLE_ABBREVS:
            # "miss" is also a verb: only a title when a name follows
            if base_clean == 'miss' and not self._name_like(next_tok):
                return None
            return base_core[0].upper() + base_core[1:]
        if prev_tok in _TITLE_ABBREVS and base_clean not in self._always_lower:
            return self.known_surnames.get(base_clean, _case_name(base_core))
        # A role word in front of a known name is part of the address:
        # "Councilwoman Hurtak", "Chairman Reddick", "Pastor Jones".
        if (base_clean in _ROLE_TITLES and next_tok
                and (next_tok in self.known_surnames or next_tok in self.context_surnames
                     or next_tok in self.agenda_words)):
            return base_core[0].upper() + base_core[1:]
        # …and the word after that when it is not an ordinary word either
        # ("Ms. Carroll Ann Bennett"; "Mr. Chairman, we" stops at "we").
        if (prev2_tok in _TITLE_ABBREVS and base_clean.isalpha()
                and dictionary_available() and not is_ordinary(base_clean)):
            return self.known_surnames.get(base_clean, _case_name(base_core))

        # Hyphenated names: each part cased, known surnames kept intact
        if '-' in base_clean and len(base_clean) > 2:
            parts = base_clean.split('-')
            is_name_like = any(
                p in self.standard_lookup or p in self.agenda_words or p in self.known_surnames
                for p in parts if len(p) > 1
            )
            if is_name_like:
                return '-'.join(self.known_surnames.get(p, p.capitalize()) for p in parts)

        if base_clean in self._always_lower or base_clean in self.skip_words:
            return None

        if base_clean in _AMBIGUOUS_MONTHS and not self._date_like(prev_tok, next_tok, next2_tok):
            return None

        if base_clean in self.standard_lookup:
            return self.standard_lookup[base_clean]
        if base_clean in self.known_surnames:
            return self.known_surnames[base_clean]
        if base_clean in self.agenda_words:
            return self.agenda_words[base_clean]
        # Common-word surnames only after a title/role: "councilwoman young"
        if base_clean in self.context_surnames and prev_tok in _NAME_TITLE_PREV:
            return self.context_surnames[base_clean]
        return dictionary_names().get(base_clean)

    # ── The tagger, on a short leash ──────────────────────────────────────

    def _is_name(self, token: str) -> bool:
        """An already capitalized word that reads as a name, not a sentence start."""
        core = re.sub(r"'s$", '', _WORD.match(token).group(2)) if _WORD.match(token) else ''
        low = core.lower()
        return core[:1].isupper() and len(core) > 1 and low not in _NOT_FROM_TAGGER and not is_ordinary(low)

    def _may_capitalize(self, low: str) -> bool:
        """May the tagger be followed on this lowercase word at all?"""
        return (len(low) > 2 and re.fullmatch(r"[a-z][a-z'-]+", low) is not None
                and not re.search(r"'(ll|re|ve|d|t|m)$", low)
                and low not in _NOT_FROM_TAGGER and low not in self._agendas_lowercase)

    def _worth_tagging(self, cased: list) -> bool:
        """False when nothing in the passage could change, which skips the
        model for most short remarks."""
        for i, token in enumerate(cased):
            match = _WORD.match(token)
            low = re.sub(r"'s$", '', match.group(2)) if match else ''
            if low[:1].islower() and self._may_capitalize(low):
                if (not is_ordinary(low) or i + 1 < len(cased) and cased[i + 1].rstrip('.,;?!') in _STREET_WORDS or i and self._is_name(cased[i - 1])
                        or i + 1 < len(cased) and self._is_name(cased[i + 1])):
                    return True
        return False

    def _apply_tagger(self, words: list, cased: list, starts: list) -> list:
        """Capitals the lists missed. The tagger only gets its way on
          * a word that is not ordinary English ("Poynor", "Gaza"), or
          * an ordinary word right beside a name ("Joe Collier", "Straz Center"),
        and never on a word the agendas usually write in lowercase."""
        out, added = list(cased), set()
        if not self._worth_tagging(cased):
            return out
        suggestions = self.tagger.suggest(words)
        beside = []
        for i, token in enumerate(cased):
            suggestion, sentence_guess = suggestions[i]
            match = _WORD.match(token)
            if not suggestion or not suggestion[0].isupper() or not match or sentence_guess:
                continue
            lead, core, trail = match.groups()
            base = re.sub(r"'s$", '', core)
            low = base.lower()
            if not base[:1].islower() or not self._may_capitalize(low):
                continue
            letters = suggestion if suggestion.lower() == core.lower() else ''
            if '-' in low:
                proper = '-'.join(p if not p or p in self._always_lower else self._case_listed(p)
                                  for p in base.split('-'))
            elif letters and not (base.isalpha() and letters[:len(base)].isupper() and len(base) > 5):
                proper = letters[:len(base)]
            else:
                proper = _case_name(base)
            candidate = lead + _match_case(base, proper) + core[len(base):] + trail
            if not is_ordinary(low):
                out[i] = candidate
                added.add(i)
            else:
                beside.append((i, candidate))
        # "Oak Avenue", "Yale Street": the tagger capitals both words
        for i, candidate in beside:
            suffix_word = _WORD.match(cased[i + 1]).group(2) if i + 1 < len(cased) and _WORD.match(cased[i + 1]) else ''
            if (suffix_word.lower() in _STREET_WORDS and suffix_word[:1].islower() and cased[i].isalpha()
                    and cased[i] not in _STREET_STOP and (suggestions[i + 1][0] or '')[:1].isupper()):
                out[i], out[i + 1] = candidate, _match_case(cased[i + 1], suffix_word.capitalize() + cased[i + 1][len(suffix_word):])
                added.update((i, i + 1))
        # Twice, so "Straz performing arts center" can carry one word further
        for _ in range(2):
            for i, candidate in beside:
                if i in added:
                    continue
                before = i > 0 and not re.search(r'[,.;:!?-]$', out[i - 1]) and self._is_name(out[i - 1])
                after = (i + 1 < len(out) and not re.search(r'[,.;:!?-]$', out[i])
                         and self._is_name(out[i + 1]))
                if before or after:
                    out[i] = candidate
                    added.add(i)
        # "mayor Buckhorn" once Buckhorn is known to be a name
        for i in range(len(out) - 1):
            if out[i] in _TITLES_BEFORE_NAMES and i + 1 in added:
                out[i] = out[i].capitalize()
        return out

    # ── A whole transcript ────────────────────────────────────────────────

    def process_transcript(self, transcript_data: Dict) -> Dict:
        """The same transcript with every speaker and passage in sentence case."""
        result = dict(transcript_data)
        result['segments'] = []
        for segment in transcript_data.get('segments', []):
            segment = dict(segment)
            if segment.get('speaker'):
                segment['speaker'] = self.capitalize_speaker(segment['speaker'])
            if segment.get('text'):
                segment['text'] = self.capitalize_text(segment['text'])
            result['segments'].append(segment)
        return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description='ALL-CAPS transcript to sentence case')
    parser.add_argument('input', type=Path, help='raw transcript JSON (ALL CAPS)')
    parser.add_argument('output', type=Path, help='where to write the capitalized JSON')
    parser.add_argument('--no-tagger', action='store_true', help='lists only, without the case tagger')
    args = parser.parse_args()

    transcript = json.loads(args.input.read_text(encoding='utf-8'))
    result = TranscriptCapitalizer(use_tagger=not args.no_tagger).process_transcript(transcript)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"✓ {len(result['segments'])} segments -> {args.output}")


if __name__ == "__main__":
    main()
