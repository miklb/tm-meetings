"""A small local model that says which letters of a sentence are capitals.

It reads lowercase words and answers upper or lower for each letter. It cannot
add, drop or change a word, it never leaves this machine, and the same text
always gets the same answer. On its own it capitalizes too much ("Item",
"City", "Aye"), so the capitalizer only takes its word for names no list knows;
see TranscriptCapitalizer._apply_tagger.

Model: 1-800-BAD-CODE/punctuation_fullstop_truecase_english (Apache 2.0),
about 210 MB, pinned below. Fetch it once with
    venv/bin/python -m src.case_tagger
"""

import hashlib
import re
import sys
import urllib.request
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent.parent / 'data' / 'models' / 'case_tagger'
_BASE = ('https://huggingface.co/1-800-BAD-CODE/punctuation_fullstop_truecase_english/resolve/'
         'b26fd1c40e88678859048898218ea4edcc24c84a/')
_FILES = {
    'punct_cap_seg_en.onnx': 'dd922d459da618cd324280889740608b76fb3e9e61d3f402291be1251f91421b',
    'spe_32k_lc_en.model': '9e86d0263de80b3b68327a21f5350c8cdf846e4c4400253c9baf05e3d44871c3',
}
_WINDOW, _OVERLAP = 240, 40      # the model reads at most 256 pieces at once


def available() -> bool:
    return all((MODEL_DIR / name).exists() for name in _FILES)


def download():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name, sha256 in _FILES.items():
        target = MODEL_DIR / name
        if not target.exists():
            print(f"Downloading {name}...")
            partial = target.with_suffix('.part')
            urllib.request.urlretrieve(_BASE + name, partial)
            partial.rename(target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != sha256:
            target.unlink()
            raise SystemExit(f"{name} did not match its checksum and was deleted. Run this again.")
    print(f"✓ Case tagger ready in {MODEL_DIR}")


class CaseTagger:
    def __init__(self, threads: int = 2):
        import onnxruntime
        import sentencepiece
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self._pieces = sentencepiece.SentencePieceProcessor(model_file=str(MODEL_DIR / 'spe_32k_lc_en.model'))
        self._session = onnxruntime.InferenceSession(
            str(MODEL_DIR / 'punct_cap_seg_en.onnx'), options, providers=['CPUExecutionProvider'])

    def suggest(self, words: list) -> list:
        """[(cased word or None, starts a sentence)] for each word given."""
        import numpy as np
        ids, owner = [], []
        for k, word in enumerate(words):
            bare = re.sub(r"[^a-z0-9'-]", '', word.lower()).strip("-'")
            if bare:
                pieces = self._pieces.encode(bare, out_type=int)
                ids += pieces
                owner += [k] * len(pieces)
        capitals, ends = [None] * len(ids), [False] * len(ids)
        done = 0
        while done < len(ids):
            start = max(0, done - _OVERLAP)
            chunk = ids[start:start + _WINDOW]
            stop = start + len(chunk)
            keep = stop if stop == len(ids) else stop - _OVERLAP
            batch = np.array([[self._pieces.bos_id()] + chunk + [self._pieces.eos_id()]], dtype=np.int64)
            _, _, caps, segments = self._session.run(None, {'input_ids': batch})
            for j in range(done, keep):
                capitals[j] = caps[0][j - start + 1]
                ends[j] = bool(segments[0][j - start + 1])
            done = keep
        out = [(None, False)] * len(words)
        j = 0
        while j < len(ids):
            k, first, letters = owner[j], j, []
            while j < len(ids) and owner[j] == k:
                for position, char in enumerate(self._pieces.id_to_piece(ids[j])[:16]):
                    if char != '\u2581':
                        letters.append(char.upper() if capitals[j][position] else char)
                j += 1
            out[k] = (''.join(letters), first == 0 or ends[first - 1])
        return out


if __name__ == '__main__':
    sys.exit(download())
