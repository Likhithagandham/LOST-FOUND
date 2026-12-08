"""Shared agent plumbing.

Each agent is a small class with one responsibility. Agents never call each other
directly: the RecoveryCoordinator sequences them, and every decision an agent makes
is written to the `agent_events` audit trail so users can see *why* something happened.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.agents.llm import ClaudeClient
from app.config import Settings
from app.db import Repository


@dataclass
class AgentContext:
    repo: Repository
    settings: Settings
    llm: ClaudeClient


class Agent:
    name = "Agent"

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx

    def log(self, action: str, detail: str, *, item_id: int | None = None, match_id: int | None = None) -> None:
        self.ctx.repo.log_event(self.name, action, detail, item_id=item_id, match_id=match_id)
