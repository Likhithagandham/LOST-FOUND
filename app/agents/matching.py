"""MatchingAgent — finds and explains likely lost↔found pairs.

Score = weighted blend of five independent signals, each in [0, 1]:

    text      TF-IDF cosine + trigram overlap of descriptions / AI captions
    image     perceptual hash + colour-histogram similarity (only if both have photos)
    category  exact / commonly-confused / unrelated
    location  exponential decay with walking distance on the campus map
    time      found must be after lost (with slack); decays as the gap grows

Missing signals (e.g. no photo) are dropped and the remaining weights renormalised,
so a text-only report is not penalised. Candidates are pre-filtered in SQL by kind,
status, compatible category and time window, so scoring cost stays proportional to
plausible candidates rather than to the whole database.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.agents.base import Agent
from app.domain import (
    ACTIVE_ITEM_STATUSES,
    ItemKind,
    ItemStatus,
    category_similarity,
    compatible_categories,
    location_similarity,
)
from app.features.image import hash_similarity, histogram_similarity
from app.features.text import build_idf, tfidf_cosine, trigram_jaccard

WEIGHTS = {"text": 0.30, "image": 0.20, "category": 0.20, "location": 0.15, "time": 0.15}
FOUND_BEFORE_LOST_SLACK = timedelta(hours=6)   # reporters misremember times
SEARCH_WINDOW = timedelta(days=30)
TIME_DECAY_HOURS = 96.0


@dataclass(frozen=True)
class MatchScore:
    score: float
    breakdown: dict[str, float]
    reasons: list[str]


def time_similarity(lost_at: datetime, found_at: datetime) -> float:
    gap = found_at - lost_at
    if gap < -FOUND_BEFORE_LOST_SLACK:
        return 0.0  # found before it was lost: impossible
    hours = max(gap.total_seconds(), 0) / 3600
    return math.exp(-hours / TIME_DECAY_HOURS)


def _text_blob(item: dict[str, Any]) -> str:
    return f"{item['title']} {item['description']} {item['location_detail']} {item['ai_summary']}"


def score_pair(lost: dict[str, Any], found: dict[str, Any], idf: dict[str, float]) -> MatchScore:
    """Pure scoring function — no I/O, fully unit-tested."""
    signals: dict[str, float] = {
        "text": 0.75 * tfidf_cosine(lost["tokens"], found["tokens"], idf)
        + 0.25 * trigram_jaccard(_text_blob(lost), _text_blob(found)),
        "category": category_similarity(lost["category"], found["category"]),
        "location": location_similarity(lost["location"], found["location"]),
        "time": time_similarity(datetime.fromisoformat(lost["occurred_at"]),
                                datetime.fromisoformat(found["occurred_at"])),
    }
    if lost.get("image_hash") and found.get("image_hash"):
        signals["image"] = 0.4 * hash_similarity(lost["image_hash"], found["image_hash"]) + \
            0.6 * histogram_similarity(lost["image_hist"], found["image_hist"])

    # Colour agreement nudges the text signal (colour is often the first thing people mention).
    shared_colors = set(lost["colors"]) & set(found["colors"])
    if shared_colors:
        signals["text"] = min(1.0, signals["text"] + 0.1 * len(shared_colors))

    total_weight = sum(WEIGHTS[k] for k in signals)
    score = sum(WEIGHTS[k] * v for k, v in signals.items()) / total_weight
    if signals["time"] == 0.0 or signals["category"] == 0.0:
        score *= 0.3  # hard contradictions dominate

    return MatchScore(round(score, 4), {k: round(v, 3) for k, v in signals.items()},
                      _explain(signals, shared_colors, lost, found))


def _explain(signals: dict[str, float], colors: set[str], lost: dict[str, Any], found: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if signals["category"] == 1.0:
        reasons.append(f"Same category ({lost['category'].replace('_', ' ')})")
    if colors:
        reasons.append("Matching colour: " + ", ".join(sorted(colors)))
    if signals["text"] >= 0.35:
        reasons.append("Descriptions share distinctive words")
    if signals.get("image", 0) >= 0.6:
        reasons.append("Photos look visually similar")
    if signals["location"] >= 0.7:
        reasons.append(f"Found close to where it was lost ({found['location']})")
    if signals["time"] >= 0.7:
        reasons.append("Found shortly after it was lost")
    if signals["time"] == 0.0:
        reasons.append("Warning: found before the reported loss time")
    return reasons


class MatchingAgent(Agent):
    name = "MatchingAgent"

    def find_matches(self, item: dict[str, Any]) -> list[tuple[dict[str, Any], MatchScore]]:
        is_lost = item["kind"] == ItemKind.LOST
        moment = datetime.fromisoformat(item["occurred_at"])
        if is_lost:
            start, end = moment - FOUND_BEFORE_LOST_SLACK, moment + SEARCH_WINDOW
        else:
            start, end = moment - SEARCH_WINDOW, moment + FOUND_BEFORE_LOST_SLACK

        candidates = self.ctx.repo.candidate_items(
            kind=(ItemKind.FOUND if is_lost else ItemKind.LOST).value,
            categories=sorted(compatible_categories(item["category"])),
            statuses=[s.value for s in ACTIVE_ITEM_STATUSES],
            start=start.isoformat(timespec="seconds"),
            end=end.isoformat(timespec="seconds"),
            exclude_owner=item["owner_id"],
        )
        if not candidates:
            self.log("search", "No plausible candidates yet — will re-check when new reports arrive.",
                     item_id=item["id"])
            return []

        idf = build_idf([item["tokens"], *(c["tokens"] for c in candidates)])
        threshold = self.ctx.settings.match_threshold
        scored = []
        for cand in candidates:
            lost, found = (item, cand) if is_lost else (cand, item)
            result = score_pair(lost, found, idf)
            if result.score >= threshold:
                scored.append((cand, result))
        scored.sort(key=lambda pair: pair[1].score, reverse=True)
        top = scored[: self.ctx.settings.max_matches_per_item]

        self.log("search", f"Scored {len(candidates)} candidate(s); {len(top)} above threshold "
                           f"{threshold:.2f}.", item_id=item["id"])
        return top

    def persist(self, item: dict[str, Any], matches: list[tuple[dict[str, Any], MatchScore]]) -> list[int]:
        """Store new matches and mark both sides as matched. Returns ids of *new* matches."""
        repo, new_ids = self.ctx.repo, []
        for cand, result in matches:
            lost, found = (item, cand) if item["kind"] == ItemKind.LOST else (cand, item)
            match_id, created = repo.upsert_match(lost["id"], found["id"], result.score,
                                                  result.breakdown, result.reasons)
            if not created:
                continue
            new_ids.append(match_id)
            for side in (lost, found):
                if side["status"] == ItemStatus.OPEN:
                    repo.set_item_status(side["id"], ItemStatus.MATCHED.value)
            self.log("match", f"Lost #{lost['id']} ↔ found #{found['id']} scored {result.score:.0%}: "
                              + "; ".join(result.reasons or ["weak signals"]), match_id=match_id,
                     item_id=item["id"])
        return new_ids
