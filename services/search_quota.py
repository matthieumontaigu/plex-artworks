from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

SearchTask = Literal["recently_added", "missing_artworks"]


class SearchQuota:
    """Track successful search requests over a rolling window."""

    def __init__(
        self,
        path: str | Path,
        *,
        brave: int = 33,
        agent_search: int = 100,
        window_s: int = 24 * 60 * 60,
    ) -> None:
        self.path = Path(path)
        self.limits = {"brave": brave, "agent_search": agent_search}
        for engine, limit in self.limits.items():
            if type(limit) is not int or limit < 0:
                raise ValueError(f"{engine} search quota must be a non-negative integer.")
        if type(window_s) is not int or window_s <= 0:
            raise ValueError("Search quota window must be a positive number of seconds.")
        self.window_s = window_s
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS search_attempts (
                    attempted_at REAL NOT NULL,
                    engine TEXT NOT NULL,
                    task TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS search_attempts_time
                ON search_attempts (attempted_at)
            """)

    def remaining(self) -> dict[str, int]:
        with closing(sqlite3.connect(self.path)) as db:
            return self._remaining(db, time.time() - self.window_s)

    def flush(self) -> None:
        """Reset the recorded usage for both engines and tasks."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM search_attempts")

    def record_success(self, engine: str, task: SearchTask) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            now = time.time()
            cutoff = now - self.window_s
            db.execute("DELETE FROM search_attempts WHERE attempted_at <= ?", (cutoff,))
            db.execute(
                "INSERT INTO search_attempts (attempted_at, engine, task) VALUES (?, ?, ?)",
                (now, engine, task),
            )

    def _remaining(self, db: sqlite3.Connection, cutoff: float) -> dict[str, int]:
        counts = dict(
            db.execute(
                "SELECT engine, COUNT(*) FROM search_attempts WHERE attempted_at > ? GROUP BY engine",
                (cutoff,),
            )
        )
        return {
            engine: max(0, limit - counts.get(engine, 0))
            for engine, limit in self.limits.items()
        }


_active_quota: ContextVar[tuple[SearchQuota, SearchTask] | None] = ContextVar(
    "active_search_quota", default=None
)


@contextmanager
def search_quota_scope(quota: SearchQuota | None, task: SearchTask) -> Iterator[None]:
    token = _active_quota.set((quota, task) if quota is not None else None)
    try:
        yield
    finally:
        _active_quota.reset(token)


def record_search_success(engine: str) -> None:
    context = _active_quota.get()
    if context is not None:
        quota, task = context
        quota.record_success(engine, task)
