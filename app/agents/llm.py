"""Optional Claude integration.

The platform is fully functional offline. When ANTHROPIC_API_KEY is set (and the
`anthropic` package is installed) agents upgrade their heuristics with Claude:
richer image understanding, better verification questions and semantic answer
grading. Every call is wrapped so that any failure falls back to the local path.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import Any

from app.config import Settings

log = logging.getLogger(__name__)


class ClaudeClient:
    def __init__(self, settings: Settings) -> None:
        self.model = settings.anthropic_model
        self._client: Any = None
        if not settings.ai_enabled:
            return
        try:
            import anthropic  # optional dependency
            self._client = anthropic.Anthropic()
        except ImportError:
            log.warning("ANTHROPIC_API_KEY is set but the 'anthropic' package is not installed; AI disabled.")

    @property
    def available(self) -> bool:
        return self._client is not None

    def structured(self, *, system: str, content: list[dict[str, Any]], schema: dict[str, Any],
                   max_tokens: int = 2000) -> dict[str, Any] | None:
        """Ask Claude for JSON matching `schema`. Returns None on any failure."""
        if not self._client:
            return None
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if response.stop_reason != "end_turn":
                log.info("Claude returned stop_reason=%s; using local fallback", response.stop_reason)
                return None
            text = next((b.text for b in response.content if b.type == "text"), "")
            return json.loads(text)
        except Exception:  # network, auth, schema — never break the workflow
            log.exception("Claude call failed; using local fallback")
            return None

    @staticmethod
    def image_block(jpeg: bytes) -> dict[str, Any]:
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.standard_b64encode(jpeg).decode()}}
