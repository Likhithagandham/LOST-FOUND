"""RecoveryCoordinator — orchestrates the specialist agents through the recovery lifecycle.

    report ─▶ Vision ─▶ Intake ─▶ Matching ─▶ Notification
                                     │
    owner claims ─▶ Verification ─▶ (pass) ─▶ hand-over code ─▶ Notification
                                     └ (fail ×3) ─▶ rejected ─▶ Notification
    finder enters code ─▶ returned ─▶ competing matches dismissed ─▶ Notification
"""
from __future__ import annotations

import hmac
import secrets
from typing import Any

from app.agents.base import Agent, AgentContext
from app.agents.intake import IntakeAgent, ItemReport
from app.agents.matching import MatchingAgent
from app.agents.notification import NotificationAgent
from app.agents.verification import VerificationAgent, VerificationResult
from app.agents.vision import VisionAgent
from app.domain import ItemStatus, MatchStatus
from app.security import hash_secret

DEFAULT_PICKUP_POINT = "Lost & Found Desk, Admin Building"


class WorkflowError(Exception):
    """A request that is valid HTTP but not allowed in the current workflow state."""


class RecoveryCoordinator(Agent):
    name = "Coordinator"

    def __init__(self, ctx: AgentContext) -> None:
        super().__init__(ctx)
        self.vision = VisionAgent(ctx)
        self.intake = IntakeAgent(ctx)
        self.matching = MatchingAgent(ctx)
        self.verification = VerificationAgent(ctx)
        self.notifier = NotificationAgent(ctx)

    # -- 1. new report ---------------------------------------------------------------
    def submit_report(self, report: ItemReport, image: bytes | None) -> dict[str, Any]:
        repo = self.ctx.repo
        vision = self.vision.analyse(image) if image else None
        values, notes = self.intake.build_record(report, vision)
        item_id = repo.create_item(values)

        if vision:
            self.vision.log("analyse", "Photo sanitised (metadata stripped) and fingerprinted"
                            + (f"; AI caption: {vision.ai_summary}" if vision.ai_summary else "")
                            + ".", item_id=item_id)
        self.intake.log("normalise", "; ".join(notes) or "Report recorded.", item_id=item_id)

        item = repo.get_item(item_id)
        assert item is not None
        matches = self.matching.find_matches(item)
        for match_id in self.matching.persist(item, matches):
            match = repo.get_match(match_id)
            assert match is not None
            lost, found = repo.get_item(match["lost_id"]), repo.get_item(match["found_id"])
            self.notifier.possible_match(lost, found, match_id, match["score"])  # type: ignore[arg-type]
        return repo.get_item(item_id)  # type: ignore[return-value]

    # -- 2. owner claims a match -------------------------------------------------------
    def start_claim(self, match: dict[str, Any]) -> list[str]:
        if match["status"] not in (MatchStatus.SUGGESTED, MatchStatus.CLAIMED):
            raise WorkflowError(f"This match is {match['status']} and can no longer be claimed")
        found = self.ctx.repo.get_item(match["found_id"])
        assert found is not None
        if found["status"] in (ItemStatus.VERIFIED, ItemStatus.RETURNED):
            raise WorkflowError("This item has already been verified for another owner")
        self.ctx.repo.set_match_status(match["id"], MatchStatus.CLAIMED.value)
        self.log("claim", "Owner started an ownership claim.", match_id=match["id"])
        return self.verification.create_challenge(match["id"], found)

    # -- 3. owner answers questions ------------------------------------------------------
    def submit_answers(self, match: dict[str, Any], answers: list[str]) -> tuple[VerificationResult, str | None]:
        """Returns the result and, when passed, the one-time pickup code (shown once)."""
        if match["status"] != MatchStatus.CLAIMED:
            raise WorkflowError("Start a claim before answering verification questions")
        repo = self.ctx.repo
        try:
            result = self.verification.evaluate(match["id"], answers)
        except PermissionError as exc:
            raise WorkflowError(str(exc)) from exc
        lost, found = repo.get_item(match["lost_id"]), repo.get_item(match["found_id"])
        assert lost is not None and found is not None

        if not result.passed:
            if result.attempts_left == 0:
                repo.set_match_status(match["id"], MatchStatus.REJECTED.value)
                self.log("reject", "Maximum attempts reached; claim rejected.", match_id=match["id"])
            self.notifier.verification_failed(lost, match["id"], result.attempts_left)
            return result, None

        code = f"{secrets.randbelow(1_000_000):06d}"
        repo.create_handover(match["id"], hash_secret(code, self.ctx.settings.secret_key), DEFAULT_PICKUP_POINT)
        repo.set_match_status(match["id"], MatchStatus.VERIFIED.value)
        repo.set_item_status(lost["id"], ItemStatus.VERIFIED.value)
        repo.set_item_status(found["id"], ItemStatus.VERIFIED.value)
        self.log("handover", f"Ownership verified; hand-over arranged at {DEFAULT_PICKUP_POINT}.",
                 match_id=match["id"])
        self.notifier.verified(lost, found, match["id"], DEFAULT_PICKUP_POINT, code)
        return result, code

    # -- 4. finder confirms hand-over ----------------------------------------------------
    def confirm_return(self, match: dict[str, Any], code: str) -> None:
        repo = self.ctx.repo
        handover = repo.get_handover(match["id"])
        if match["status"] != MatchStatus.VERIFIED or handover is None or handover["completed_at"]:
            raise WorkflowError("There is no pending hand-over for this match")
        if not hmac.compare_digest(handover["code_hash"], hash_secret(code.strip(), self.ctx.settings.secret_key)):
            self.log("handover", "Incorrect pickup code entered.", match_id=match["id"])
            raise WorkflowError("Incorrect pickup code")

        repo.complete_handover(match["id"])
        repo.set_match_status(match["id"], MatchStatus.RETURNED.value)
        for item_id in (match["lost_id"], match["found_id"]):
            repo.set_item_status(item_id, ItemStatus.RETURNED.value)
            for other in repo.matches_for_item(item_id):
                if other["id"] != match["id"] and other["status"] in (MatchStatus.SUGGESTED, MatchStatus.CLAIMED):
                    repo.set_match_status(other["id"], MatchStatus.DISMISSED.value)
        self.log("close", "Item returned to owner; competing matches dismissed.", match_id=match["id"])
        lost, found = repo.get_item(match["lost_id"]), repo.get_item(match["found_id"])
        self.notifier.returned(lost, found, match["id"])  # type: ignore[arg-type]

    # -- owner rejects a suggestion -----------------------------------------------------
    def dismiss(self, match: dict[str, Any]) -> None:
        if match["status"] not in (MatchStatus.SUGGESTED, MatchStatus.CLAIMED):
            raise WorkflowError("Only open suggestions can be dismissed")
        self.ctx.repo.set_match_status(match["id"], MatchStatus.DISMISSED.value)
        self.log("dismiss", "Owner said this is not their item.", match_id=match["id"])
