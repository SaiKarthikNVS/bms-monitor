from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Set, Tuple

from .models import Show


class State:
    """Shows seen so far (new-shows mode). The seat watch keeps its state in memory."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS theatres (
                name TEXT PRIMARY KEY,
                baseline_done INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS shows (
                key TEXT PRIMARY KEY,
                theatre TEXT, movie TEXT, date TEXT, time TEXT, href TEXT,
                first_seen TEXT, last_seen TEXT, open_cats TEXT
            );
            """
        )
        # older DBs predate open_cats
        if "open_cats" not in {r[1] for r in self.db.execute("PRAGMA table_info(shows)")}:
            self.db.execute("ALTER TABLE shows ADD COLUMN open_cats TEXT")
        self.db.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    def baseline_done(self, theatre: str) -> bool:
        row = self.db.execute("SELECT baseline_done FROM theatres WHERE name=?", (theatre,)).fetchone()
        return bool(row and row[0])

    def mark_baseline(self, theatre: str):
        self.db.execute(
            "INSERT INTO theatres(name, baseline_done) VALUES(?,1) "
            "ON CONFLICT(name) DO UPDATE SET baseline_done=1",
            (theatre,),
        )
        self.db.commit()

    def upsert_show(self, show: Show, open_cats: Set[str] = frozenset()) -> Tuple[bool, Set[str]]:
        """Record a sighting with the price categories currently bookable.

        Returns (is_new, categories that were not bookable last time but are now).
        """
        now = self._now()
        cats = ",".join(sorted(open_cats))
        row = self.db.execute("SELECT open_cats FROM shows WHERE key=?", (show.key,)).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO shows(key, theatre, movie, date, time, href, first_seen, last_seen, open_cats) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (show.key, show.theatre, show.movie, show.date, show.time, show.href, now, now, cats),
            )
            newly_open: Set[str] = set()
        else:
            self.db.execute("UPDATE shows SET last_seen=?, href=COALESCE(?, href), open_cats=? WHERE key=?",
                            (now, show.href, cats, show.key))
            newly_open = set(open_cats) - set((row[0] or "").split(",")) - {""}
        self.db.commit()
        return row is None, newly_open
