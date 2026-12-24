"""Which words are ordinary English, and which are only ever names.

Both answers come from the word lists macOS ships in /usr/share/dict. The main
one is the 1934 Webster's: it lists base forms only (no "has", "asked" or
"cities") and nothing newer, so is_ordinary() also accepts the regular endings
and the `modern_words` in data/capitalization_config.json.
"""

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

WORDS_PATH = Path('/usr/share/dict/words')
GIVEN_NAMES_PATH = Path('/usr/share/dict/propernames')
CONFIG_PATH = Path(__file__).resolve().parent.parent / 'data' / 'capitalization_config.json'

# Common forms no ending rule can reach
_IRREGULAR = frozenset(
    "has had was were been does did done goes went gone says said made kept held told "
    "felt left lost paid sold sent spent built met led ran sat stood brought bought "
    "thought taught caught found given taken shown known grown written driven chosen "
    "men women children people feet lives wives".split())
_ENDINGS = (('ies', 'y'), ('ied', 'y'), ('es', ''), ('s', ''), ('ed', ''), ('ed', 'e'),
            ('ing', ''), ('ing', 'e'), ('er', ''), ('er', 'e'), ('ers', ''), ('ers', 'e'))


def _read(path):
    try:
        return [w.strip() for w in path.read_text(encoding='utf-8', errors='ignore').splitlines()]
    except OSError:
        logger.warning("%s not found — common-word filtering is limited", path)
        return []


@lru_cache(maxsize=None)
def _lists():
    entries = [w for w in _read(WORDS_PATH) if w.isalpha()]
    lower = {w for w in entries if w.islower()}
    try:
        modern = set(json.loads(CONFIG_PATH.read_text(encoding='utf-8')).get('modern_words', []))
    except OSError:
        modern = set()
    names = {w for w in entries if w[0].isupper()} | {w for w in _read(GIVEN_NAMES_PATH) if w.isalpha()}
    return frozenset(lower | modern | _IRREGULAR), frozenset(names)


def dictionary_available() -> bool:
    return len(_lists()[0]) > 1000


@lru_cache(maxsize=200_000)
def is_ordinary(word: str) -> bool:
    """True when `word` (lowercase) is an everyday English word."""
    words = _lists()[0]
    if word in words:
        return True
    if '-' in word:
        return all(len(p) < 2 or is_ordinary(p) for p in word.split('-'))
    for ending, base in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3 and word[:-len(ending)] + base in words:
            return True
    # Doubled consonant: "permitted", "running"
    stem = re.sub(r'(ed|ing|er)$', '', word)
    return stem != word and len(stem) > 3 and stem[-1] == stem[-2] and stem[:-1] in words


@lru_cache(maxsize=None)
def dictionary_names() -> dict:
    """{lowercase: "Proper"} for words the dictionary lists only as names
    ("Baptist", "Miami", "Yvette"), never as an ordinary word."""
    return {w.lower(): w for w in _lists()[1] if len(w) > 2 and not is_ordinary(w.lower())}
