"""Translation cache keyed by the hash of the exact request.

The same request always gets the same stored answer, so a run that is interrupted
(or repeated) pays for no paragraph twice. The key covers model, prompts and context,
so changing the glossary, model or neighbouring text correctly misses the cache.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path


def request_key(identity: str, system: str, user: str) -> str:
    h = hashlib.sha256()
    for part in (identity, system, user):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()


class Cache:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute(
                "create table if not exists t (k text primary key, v text not null, pt int, ct int)"
            )
            self._db.execute("create table if not exists spend (usd real not null)")
            self._db.commit()

    def spent(self) -> float:
        """Money billed so far for this book, across every earlier run."""
        with self._lock:
            return float(self._db.execute("select coalesce(sum(usd), 0) from spend").fetchone()[0])

    def add_spend(self, usd: float) -> None:
        with self._lock:
            self._db.execute("insert into spend values (?)", (usd,))
            self._db.commit()  # an interrupted run still counts what it was billed

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("select v from t where k=?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key: str, value: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        with self._lock:
            self._db.execute("insert or replace into t values (?,?,?,?)", (key, value, prompt_tokens, completion_tokens))
            self._db.commit()  # commit per paragraph: an interrupt loses at most the one in flight

    def close(self) -> None:
        with self._lock:
            self._db.close()
