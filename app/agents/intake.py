"""IntakeAgent — normalises a raw report into a structured, matchable record."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.agents.base import Agent
from app.agents.vision import VisionResult
from app.domain import CATEGORIES, ItemKind, ItemStatus
from app.features.text import classify_category, extract_colors, tokenize


@dataclass(frozen=True)
class ItemReport:
    kind: ItemKind
    owner_id: int
    title: str
    description: str
    location: str
    location_detail: str
    occurred_at: datetime
    category: str | None = None
    secret_details: str = ""


def to_utc_iso(moment: datetime) -> str:
    """Store every timestamp as UTC ISO-8601 so string comparison in SQL is chronological."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat(timespec="seconds")


class IntakeAgent(Agent):
    name = "IntakeAgent"

    def build_record(self, report: ItemReport, vision: VisionResult | None) -> tuple[dict, list[str]]:
        """Returns (db values, human-readable notes on what was inferred)."""
        notes: list[str] = []
        text = f"{report.title} {report.description}"

        category = report.category if report.category in CATEGORIES else None
        if not category and vision and vision.ai_category:
            category = vision.ai_category
            notes.append(f"category '{category}' inferred from photo")
        if not category:
            category = classify_category(report.title, report.description)
            notes.append(f"category '{category}' inferred from description")

        colors = set(extract_colors(text))
        if vision:
            colors |= set(vision.ai_colors) | set(vision.fingerprint.colors)
        if colors:
            notes.append("colours: " + ", ".join(sorted(colors)))

        ai_summary = vision.ai_summary if vision else ""
        tokens = tokenize(f"{text} {report.location_detail} {ai_summary} {' '.join(sorted(colors))}")

        values = {
            "kind": report.kind.value,
            "owner_id": report.owner_id,
            "title": report.title,
            "description": report.description,
            "category": category,
            "colors": sorted(colors),
            "location": report.location,
            "location_detail": report.location_detail,
            "occurred_at": to_utc_iso(report.occurred_at),
            "image_file": vision.image_file if vision else None,
            "image_hash": vision.fingerprint.dhash if vision else None,
            "image_hist": vision.fingerprint.histogram if vision else None,
            "tokens": tokens,
            "ai_summary": ai_summary,
            "secret_details": report.secret_details,
            "status": ItemStatus.OPEN.value,
        }
        return values, notes
