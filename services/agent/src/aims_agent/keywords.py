"""Keyword vectors for the keyword side collection (11-24, after search v2's D10 measurement).

Korean is split into overlapping two-character pieces and other words are kept whole, so "백업" matches
"백업은" without a morphological analyser and a one-letter name such as "C" still counts. A block is
indexed with its place in front ("document title > heading path"), so a question naming a project or a
section reaches its blocks. Repeating a word helps less each time (in the spirit of BM25); Qdrant
multiplies each piece by its rarity across the collection (IDF modifier).

Changing how pieces are cut or weighted changes RULE. A keyword point stores the rule it was built with,
and points of another rule are rebuilt by the next publication or backfill.
"""
from __future__ import annotations

from hashlib import sha256
import re

RULE = "kw-bigram-v1"
VECTOR = "keywords"  # the sparse vector's name in the keyword collection
_K1 = 1.2
_B = 0.75
# Fixed, so a block's weights never depend on the rest of the collection. 400 is the value the offline
# comparison of 11-24 was measured with (taken from search v2); short blocks weigh a little more.
_AVERAGE_TERMS = 400
_WORD = re.compile(r"[0-9a-z]+|[가-힣]+")


def place(title: str, heading: str) -> str:
    """The line put in front of a block's text: where it sits."""
    return " > ".join(part for part in (" ".join(title.split()), heading or "") if part)


def terms(text: str) -> list[str]:
    found = []
    for word in _WORD.findall(text.lower()):
        if "가" <= word[0] <= "힣" and len(word) > 1:
            found.extend(word[i:i + 2] for i in range(len(word) - 1))
        else:
            found.append(word)
    return found


def _index(term: str) -> int:
    # A stable 32-bit number for each piece, the same in every process (Python's hash() is not).
    return int.from_bytes(sha256(term.encode()).digest()[:4], "big")


def block_vector(text: str) -> dict:
    """The sparse vector of a block (its place line and text). Empty indices when it has no words."""
    counts = {}
    for term in terms(text):
        counts[term] = counts.get(term, 0) + 1
    length = sum(counts.values())
    norm = _K1 * (1 - _B + _B * length / _AVERAGE_TERMS)
    weights = {}
    for term, count in counts.items():
        # Two pieces may share a number; their weights add up rather than one replacing the other.
        index = _index(term)
        weights[index] = weights.get(index, 0.0) + count * (_K1 + 1) / (count + norm)
    indices = sorted(weights)
    return {"indices": indices, "values": [round(weights[i], 6) for i in indices]}


def query_vector(question: str) -> dict:
    """The sparse vector of a question: each piece once, so a repeated word does not dominate."""
    indices = sorted({_index(term) for term in terms(question)})
    return {"indices": indices, "values": [1.0] * len(indices)}


def rrf(*rankings, k: int = 60) -> list:
    """Reciprocal rank fusion: each ranking adds 1/(k + rank). k=60 is the usual constant; it keeps one
    first place from outweighing agreement between rankings. Ties keep first-seen order."""
    scores = {}
    for ranking in rankings:
        for rank, key in enumerate(ranking, 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda key: -scores[key])
