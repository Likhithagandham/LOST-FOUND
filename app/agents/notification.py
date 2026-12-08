"""NotificationAgent — tells the right person the right thing, without leaking privacy.

Finders and owners never see each other's contact details through notifications;
the platform mediates the hand-over with a one-time pickup code.
"""
from __future__ import annotations

from typing import Any

from app.agents.base import Agent


class NotificationAgent(Agent):
    name = "NotificationAgent"

    def _send(self, user_id: int, recipient: str, kind: str, message: str, match_id: int | None = None) -> None:
        self.ctx.repo.notify(user_id, kind, message, match_id)
        # The audit trail is visible to both parties, so it records *that* a message was sent,
        # never its content (which may contain the owner's one-time pickup code).
        self.log("notify", f"Sent '{kind}' notification to the {recipient}.", match_id=match_id)

    def possible_match(self, lost: dict[str, Any], found: dict[str, Any], match_id: int, score: float) -> None:
        confident = score >= self.ctx.settings.high_confidence
        prefix = "Strong match" if confident else "Possible match"
        self._send(lost["owner_id"], "owner", "match",
                   f"{prefix} ({score:.0%}) for your lost '{lost['title']}': a '{found['title']}' was found "
                   f"at {found['location']}. Open it to verify ownership.", match_id)
        self._send(found["owner_id"], "finder", "match",
                   f"Your found '{found['title']}' may belong to someone who reported a loss. "
                   "We'll let you know once they verify ownership.", match_id)

    def verification_failed(self, lost: dict[str, Any], match_id: int, attempts_left: int) -> None:
        if attempts_left:
            msg = f"Your answers for '{lost['title']}' didn't match the finder's notes. {attempts_left} attempt(s) left."
        else:
            msg = f"Verification for '{lost['title']}' was unsuccessful. Visit the Lost & Found desk for help."
        self._send(lost["owner_id"], "owner", "verification", msg, match_id)

    def verified(self, lost: dict[str, Any], found: dict[str, Any], match_id: int,
                 pickup_point: str, code: str) -> None:
        self._send(lost["owner_id"], "owner", "verified",
                   f"Ownership verified! Collect your '{lost['title']}' at {pickup_point}. "
                   f"Your one-time pickup code is {code} — share it only at hand-over.", match_id)
        self._send(found["owner_id"], "finder", "verified",
                   f"The owner of '{found['title']}' has been verified. Please drop it at {pickup_point} "
                   "(or meet there) and enter their pickup code to confirm the return.", match_id)

    def returned(self, lost: dict[str, Any], found: dict[str, Any], match_id: int) -> None:
        self._send(lost["owner_id"], "owner", "returned", f"'{lost['title']}' is back with you. Case closed!", match_id)
        self._send(found["owner_id"], "finder", "returned",
                   f"Thank you! '{found['title']}' was returned to its owner.", match_id)
