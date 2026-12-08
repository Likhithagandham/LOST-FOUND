"""VisionAgent — turns an uploaded photo into searchable signals."""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from app.agents.base import Agent
from app.domain import CATEGORIES, COLOR_WORDS
from app.features.image import ImageFingerprint, image_fingerprint, sanitize_image

_VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "colors": {"type": "array", "items": {"type": "string", "enum": sorted(set(COLOR_WORDS.values()))}},
        "summary": {"type": "string"},
    },
    "required": ["category", "colors", "summary"],
    "additionalProperties": False,
}

_VISION_PROMPT = (
    "You catalogue items for a campus lost-and-found desk. Describe the single main object in the "
    "photo: its category, main colours, and a one-sentence factual summary (brand, model, visible "
    "marks). Never transcribe personal data such as names, ID numbers or card numbers."
)


@dataclass
class VisionResult:
    image_file: str
    fingerprint: ImageFingerprint
    ai_category: str | None = None
    ai_summary: str = ""
    ai_colors: list[str] = field(default_factory=list)


class VisionAgent(Agent):
    name = "VisionAgent"

    def analyse(self, raw: bytes) -> VisionResult:
        settings = self.ctx.settings
        jpeg = sanitize_image(raw, settings.max_image_side)
        filename = f"{secrets.token_urlsafe(16)}.jpg"  # unguessable, never user-controlled
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        (settings.upload_dir / filename).write_bytes(jpeg)

        result = VisionResult(image_file=filename, fingerprint=image_fingerprint(jpeg))

        described = self.ctx.llm.structured(
            system=_VISION_PROMPT,
            content=[self.ctx.llm.image_block(jpeg), {"type": "text", "text": "Catalogue this item."}],
            schema=_VISION_SCHEMA,
        )
        if described:
            result.ai_category = described["category"]
            result.ai_colors = described["colors"]
            result.ai_summary = described["summary"][:300]
        return result
