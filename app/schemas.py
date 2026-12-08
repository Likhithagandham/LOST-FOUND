"""Request validation models and response serialisers.

Serialisers are allow-lists: a field is only exposed if it is named here, so
private data (finder's secret details, internal feature vectors, owner ids)
cannot leak by accident when the database schema grows.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

EMAIL_PATTERN = r"^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$"


class RegisterIn(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    name: str = Field(min_length=2, max_length=60)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def strong_enough(cls, value: str) -> str:
        if value.isalpha() or value.isdigit():
            raise ValueError("Password must mix letters with numbers or symbols")
        return value

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return value.strip()


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class AnswersIn(BaseModel):
    answers: list[str] = Field(min_length=1, max_length=5)

    @field_validator("answers")
    @classmethod
    def limit_length(cls, value: list[str]) -> list[str]:
        return [a.strip()[:500] for a in value]


class ConfirmReturnIn(BaseModel):
    code: str = Field(pattern=r"^\s*\d{6}\s*$")


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    return {"id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"]}


def public_item(item: dict[str, Any]) -> dict[str, Any]:
    """Safe for anyone signed in to see."""
    return {
        "id": item["id"],
        "kind": item["kind"],
        "title": item["title"],
        "description": item["description"],
        "category": item["category"],
        "colors": item["colors"],
        "location": item["location"],
        "location_detail": item["location_detail"],
        "occurred_at": item["occurred_at"],
        "image_url": f"/uploads/{item['image_file']}" if item["image_file"] else None,
        "ai_summary": item["ai_summary"],
        "status": item["status"],
        "created_at": item["created_at"],
    }


def owner_item(item: dict[str, Any]) -> dict[str, Any]:
    """For the reporter themselves — includes their own private notes."""
    return {**public_item(item), "secret_details": item["secret_details"], "is_mine": True}


def public_match(match: dict[str, Any], counterpart: dict[str, Any], viewer_role: str) -> dict[str, Any]:
    return {
        "id": match["id"],
        "score": match["score"],
        "breakdown": match["breakdown"],
        "reasons": match["reasons"],
        "status": match["status"],
        "viewer_role": viewer_role,  # "owner" (lost side) or "finder"
        "counterpart": public_item(counterpart),
        "created_at": match["created_at"],
    }


def public_event(event: dict[str, Any]) -> dict[str, Any]:
    return {k: event[k] for k in ("id", "agent", "action", "detail", "item_id", "match_id", "created_at")}
