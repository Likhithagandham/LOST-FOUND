"""Application settings, loaded once from environment variables.

Every tunable lives here so behaviour can be changed without touching code.
"""
from __future__ import annotations

import os
import secrets
import warnings
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env support (KEY=VALUE lines); real environment variables always win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#") and value.strip():
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _secret_key() -> str:
    key = os.getenv("SECRET_KEY", "")
    if len(key) >= 32:
        return key
    warnings.warn(
        "SECRET_KEY not set (or shorter than 32 chars); using a random per-process key. "
        "Sessions will not survive a restart.",
        stacklevel=2,
    )
    return secrets.token_urlsafe(48)


@dataclass(frozen=True)
class Settings:
    database_path: Path = field(
        default_factory=lambda: Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "lostfound.db"))
    )
    upload_dir: Path = field(
        default_factory=lambda: Path(os.getenv("UPLOAD_DIR", BASE_DIR / "data" / "uploads"))
    )
    secret_key: str = field(default_factory=_secret_key)
    token_ttl_seconds: int = field(default_factory=lambda: _env_int("TOKEN_TTL_SECONDS", 8 * 3600))
    cookie_secure: bool = field(default_factory=lambda: os.getenv("COOKIE_SECURE", "false").lower() == "true")
    admin_emails: frozenset[str] = field(
        default_factory=lambda: frozenset(
            e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()
        )
    )

    # Uploads
    max_upload_bytes: int = field(default_factory=lambda: _env_int("MAX_UPLOAD_BYTES", 5 * 1024 * 1024))
    max_image_side: int = 1024

    # Matching
    match_threshold: float = field(default_factory=lambda: _env_float("MATCH_THRESHOLD", 0.50))
    high_confidence: float = field(default_factory=lambda: _env_float("HIGH_CONFIDENCE", 0.75))
    max_matches_per_item: int = 5

    # Verification
    verification_pass_score: float = field(default_factory=lambda: _env_float("VERIFICATION_PASS_SCORE", 0.6))
    max_verification_attempts: int = 3

    # Rate limiting (requests per window per client)
    auth_rate_limit: int = 10
    auth_rate_window_s: int = 60

    # Optional Claude integration — the app runs fully offline without it.
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"))
    ai_enabled: bool = field(
        default_factory=lambda: bool(os.getenv("ANTHROPIC_API_KEY"))
        and os.getenv("AI_DISABLED", "false").lower() != "true"
    )


settings = Settings()
