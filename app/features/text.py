"""Lightweight, dependency-free text analysis used by the agents.

Pure functions only — trivially unit-testable and deterministic.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher

from app.domain import CATEGORY_KEYWORDS, COLOR_WORDS

_TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    "a an the and or of in on at to for with my i it is was this that from near by its "
    "have has had be been some any lost found left item please very small big one two "
    "around about there here me we our your his her their colour color".split()
)
_SYNONYMS = {
    "mobile": "phone", "cellphone": "phone", "smartphone": "phone",
    "spectacles": "glasses", "specs": "glasses", "earphones": "earbuds",
    "airpods": "earbuds", "rucksack": "backpack", "purse": "wallet",
    "grey": "gray", "silver": "gray", "navy": "blue", "maroon": "red",
}


def tokenize(text: str) -> list[str]:
    """Lower-case, strip stopwords, and fold common synonyms together."""
    tokens = _TOKEN_RE.findall(text.lower())
    return [_SYNONYMS.get(t, t) for t in tokens if t not in STOPWORDS and len(t) > 1]


def _keyword_score(text: str, keywords: tuple[str, ...]) -> float:
    lowered = f" {text.lower()} "
    token_set = set(_TOKEN_RE.findall(lowered))
    return sum((2.0 if f" {kw} " in lowered else 0.0) if " " in kw else (1.0 if kw in token_set else 0.0)
               for kw in keywords)


def classify_category(title: str, description: str = "") -> str:
    """Pick the best-matching category. The title names the object ("backpack"), while the
    description often mentions related things ("laptop sleeve"), so title hits weigh double."""
    best, best_score = "other", 0.0
    for category, keywords in CATEGORY_KEYWORDS.items():
        score = 2 * _keyword_score(title, keywords) + _keyword_score(description, keywords)
        if score > best_score:
            best, best_score = category, score
    return best


def extract_colors(text: str) -> list[str]:
    found = {COLOR_WORDS[t] for t in _TOKEN_RE.findall(text.lower()) if t in COLOR_WORDS}
    return sorted(found)


def tfidf_cosine(query: Sequence[str], doc: Sequence[str], idf: dict[str, float]) -> float:
    """Cosine similarity between two token lists weighted by inverse document frequency."""
    if not query or not doc:
        return 0.0
    qv, dv = Counter(query), Counter(doc)
    default_idf = max(idf.values(), default=1.0)
    dot = sum(qv[t] * dv[t] * idf.get(t, default_idf) ** 2 for t in qv.keys() & dv.keys())
    qn = math.sqrt(sum((c * idf.get(t, default_idf)) ** 2 for t, c in qv.items()))
    dn = math.sqrt(sum((c * idf.get(t, default_idf)) ** 2 for t, c in dv.items()))
    return dot / (qn * dn) if qn and dn else 0.0


def build_idf(documents: Iterable[Sequence[str]]) -> dict[str, float]:
    docs = [set(d) for d in documents]
    n = len(docs)
    df = Counter(t for d in docs for t in d)
    return {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items()}


def trigram_jaccard(a: str, b: str) -> float:
    """Character-trigram overlap: robust to typos ("wallett", "blu")."""
    def grams(s: str) -> set[str]:
        s = f"  {' '.join(tokenize(s))} "
        return {s[i:i + 3] for i in range(len(s) - 2)}
    ga, gb = grams(a), grams(b)
    return len(ga & gb) / len(ga | gb) if ga and gb else 0.0


def fuzzy_token_recall(expected: str, answer: str, threshold: float = 0.8) -> float:
    """Share of the expected answer's key terms present (fuzzily) in the given answer.

    Numbers must match exactly — "last digits 4821" must not accept "4820".
    """
    expected_tokens = set(tokenize(expected))
    if not expected_tokens:
        return 0.0
    answer_tokens = set(tokenize(answer))
    hits = 0
    for token in expected_tokens:
        if token in answer_tokens:
            hits += 1
        elif not token.isdigit() and any(
            not a.isdigit() and SequenceMatcher(None, token, a).ratio() >= threshold for a in answer_tokens
        ):
            hits += 1
    return hits / len(expected_tokens)
