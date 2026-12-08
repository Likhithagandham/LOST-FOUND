"""SQLite persistence layer.

All SQL lives here and uses bound parameters exclusively (no string-built queries
with user input), so the rest of the app never touches raw SQL.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'member',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('lost', 'found')),
    owner_id        INTEGER NOT NULL REFERENCES users(id),
    title           TEXT NOT NULL,
    description     TEXT NOT NULL,
    category        TEXT NOT NULL,
    colors          TEXT NOT NULL DEFAULT '[]',
    location        TEXT NOT NULL,
    location_detail TEXT NOT NULL DEFAULT '',
    occurred_at     TEXT NOT NULL,
    image_file      TEXT,
    image_hash      TEXT,
    image_hist      TEXT,
    tokens          TEXT NOT NULL DEFAULT '[]',
    ai_summary      TEXT NOT NULL DEFAULT '',
    secret_details  TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_items_candidates ON items(kind, status, category, occurred_at);
CREATE INDEX IF NOT EXISTS ix_items_owner ON items(owner_id);

CREATE TABLE IF NOT EXISTS matches (
    id         INTEGER PRIMARY KEY,
    lost_id    INTEGER NOT NULL REFERENCES items(id),
    found_id   INTEGER NOT NULL REFERENCES items(id),
    score      REAL NOT NULL,
    breakdown  TEXT NOT NULL,
    reasons    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'suggested',
    created_at TEXT NOT NULL,
    UNIQUE (lost_id, found_id)
);
CREATE INDEX IF NOT EXISTS ix_matches_found ON matches(found_id);

CREATE TABLE IF NOT EXISTS verifications (
    match_id   INTEGER PRIMARY KEY REFERENCES matches(id),
    questions  TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_score REAL,
    passed     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handovers (
    match_id     INTEGER PRIMARY KEY REFERENCES matches(id),
    code_hash    TEXT NOT NULL,
    pickup_point TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    kind       TEXT NOT NULL,
    message    TEXT NOT NULL,
    match_id   INTEGER,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notifications_user ON notifications(user_id, is_read);

CREATE TABLE IF NOT EXISTS agent_events (
    id         INTEGER PRIMARY KEY,
    agent      TEXT NOT NULL,
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL,
    item_id    INTEGER,
    match_id   INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_item ON agent_events(item_id);
CREATE INDEX IF NOT EXISTS ix_events_match ON agent_events(match_id);
"""

_JSON_COLUMNS = frozenset({"colors", "image_hist", "tokens", "breakdown", "reasons", "questions"})


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in _JSON_COLUMNS & out.keys():
        if out[key] is not None:
            out[key] = json.loads(out[key])
    return out


def init_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)


@contextmanager
def connect(path: Path) -> Iterator[Repository]:
    # One connection per unit of work; FastAPI may hand it between worker threads, but it is
    # never used concurrently, so the same-thread check can be safely relaxed.
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield Repository(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class Repository:
    """Thin data-access object; one instance per request/unit of work."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # -- generic helpers -------------------------------------------------
    def _one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        return _row_to_dict(self.conn.execute(sql, params).fetchone())

    def _all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return [_row_to_dict(r) for r in self.conn.execute(sql, params).fetchall()]  # type: ignore[misc]

    def _insert(self, table: str, values: dict[str, Any]) -> int:
        # Table/column names come from code, never from user input.
        cols = list(values)
        data = [json.dumps(v) if k in _JSON_COLUMNS and v is not None else v for k, v in values.items()]
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        return int(self.conn.execute(sql, data).lastrowid)  # type: ignore[arg-type]

    # -- users -------------------------------------------------------------
    def create_user(self, email: str, name: str, password_hash: str, role: str) -> int:
        return self._insert("users", {"email": email, "name": name, "password_hash": password_hash,
                                      "role": role, "created_at": utcnow()})

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE email = ?", (email,))

    # -- items ---------------------------------------------------------------
    def create_item(self, values: dict[str, Any]) -> int:
        return self._insert("items", {**values, "created_at": utcnow()})

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM items WHERE id = ?", (item_id,))

    def list_items(self, *, owner_id: int | None = None, kind: str | None = None,
                   statuses: Sequence[str] | None = None, limit: int = 100) -> list[dict[str, Any]]:
        clauses, params = ["1 = 1"], []
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if statuses:
            clauses.append(f"status IN ({', '.join('?' * len(statuses))})")
            params.extend(statuses)
        params.append(limit)
        return self._all(f"SELECT * FROM items WHERE {' AND '.join(clauses)} "
                         "ORDER BY created_at DESC, id DESC LIMIT ?", params)

    def candidate_items(self, *, kind: str, categories: Sequence[str], statuses: Sequence[str],
                        start: str, end: str, exclude_owner: int, limit: int = 500) -> list[dict[str, Any]]:
        """Index-backed pre-filter so scoring only runs on plausible candidates."""
        return self._all(
            f"""SELECT * FROM items
                WHERE kind = ? AND status IN ({', '.join('?' * len(statuses))})
                  AND category IN ({', '.join('?' * len(categories))})
                  AND occurred_at BETWEEN ? AND ? AND owner_id != ?
                ORDER BY occurred_at DESC LIMIT ?""",
            [kind, *statuses, *categories, start, end, exclude_owner, limit],
        )

    def set_item_status(self, item_id: int, status: str) -> None:
        self.conn.execute("UPDATE items SET status = ? WHERE id = ?", (status, item_id))

    # -- matches ---------------------------------------------------------------
    def upsert_match(self, lost_id: int, found_id: int, score: float,
                     breakdown: dict[str, float], reasons: list[str]) -> tuple[int, bool]:
        """Returns (match_id, created)."""
        existing = self._one("SELECT id FROM matches WHERE lost_id = ? AND found_id = ?", (lost_id, found_id))
        if existing:
            return existing["id"], False
        match_id = self._insert("matches", {"lost_id": lost_id, "found_id": found_id, "score": score,
                                            "breakdown": breakdown, "reasons": reasons,
                                            "status": "suggested", "created_at": utcnow()})
        return match_id, True

    def get_match(self, match_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM matches WHERE id = ?", (match_id,))

    def matches_for_item(self, item_id: int) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM matches WHERE lost_id = ? OR found_id = ? ORDER BY score DESC",
                         (item_id, item_id))

    def set_match_status(self, match_id: int, status: str) -> None:
        self.conn.execute("UPDATE matches SET status = ? WHERE id = ?", (status, match_id))

    # -- verification ----------------------------------------------------------
    def create_verification(self, match_id: int, questions: list[dict[str, str]]) -> None:
        self._insert("verifications", {"match_id": match_id, "questions": questions, "created_at": utcnow()})

    def get_verification(self, match_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM verifications WHERE match_id = ?", (match_id,))

    def record_attempt(self, match_id: int, score: float, passed: bool) -> None:
        self.conn.execute(
            "UPDATE verifications SET attempts = attempts + 1, last_score = ?, passed = ? WHERE match_id = ?",
            (score, int(passed), match_id),
        )

    # -- handover --------------------------------------------------------------
    def create_handover(self, match_id: int, code_hash: str, pickup_point: str) -> None:
        self._insert("handovers", {"match_id": match_id, "code_hash": code_hash,
                                   "pickup_point": pickup_point, "created_at": utcnow()})

    def get_handover(self, match_id: int) -> dict[str, Any] | None:
        return self._one("SELECT * FROM handovers WHERE match_id = ?", (match_id,))

    def complete_handover(self, match_id: int) -> None:
        self.conn.execute("UPDATE handovers SET completed_at = ? WHERE match_id = ?", (utcnow(), match_id))

    # -- notifications -----------------------------------------------------------
    def notify(self, user_id: int, kind: str, message: str, match_id: int | None = None) -> int:
        return self._insert("notifications", {"user_id": user_id, "kind": kind, "message": message,
                                              "match_id": match_id, "created_at": utcnow()})

    def list_notifications(self, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                         (user_id, limit))

    def mark_notifications_read(self, user_id: int) -> None:
        self.conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user_id,))

    # -- agent audit trail ---------------------------------------------------------
    def log_event(self, agent: str, action: str, detail: str,
                  item_id: int | None = None, match_id: int | None = None) -> None:
        self._insert("agent_events", {"agent": agent, "action": action, "detail": detail,
                                      "item_id": item_id, "match_id": match_id, "created_at": utcnow()})

    def events_for(self, *, item_ids: Sequence[int] = (), match_ids: Sequence[int] = (),
                   limit: int = 100) -> list[dict[str, Any]]:
        if not item_ids and not match_ids:
            return []
        ids_i = list(item_ids) or [-1]
        ids_m = list(match_ids) or [-1]
        return self._all(
            f"""SELECT * FROM agent_events
                WHERE item_id IN ({', '.join('?' * len(ids_i))}) OR match_id IN ({', '.join('?' * len(ids_m))})
                ORDER BY id ASC LIMIT ?""",
            [*ids_i, *ids_m, limit],
        )

    def recent_events(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM agent_events ORDER BY id DESC LIMIT ?", (limit,))

    def stats(self) -> dict[str, int]:
        row = self.conn.execute(
            """SELECT
                 (SELECT COUNT(*) FROM items WHERE kind = 'lost')  AS lost,
                 (SELECT COUNT(*) FROM items WHERE kind = 'found') AS found,
                 (SELECT COUNT(*) FROM matches)                    AS matches,
                 (SELECT COUNT(*) FROM matches WHERE status = 'returned') AS returned,
                 (SELECT COUNT(*) FROM agent_events)               AS agent_actions"""
        ).fetchone()
        return dict(row)
