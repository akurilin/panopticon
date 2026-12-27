"""Local focus intervals. The watcher serializes writes, the dashboard reads by date."""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from panopticon.policy import UserMode, Verdict, WatcherState

HISTORY_PATH = Path.home() / "Library/Application Support/Panopticon/history.sqlite3"
HEARTBEAT_SECONDS = 30
OFF = "off"
UNKNOWN = "unknown"
logger = logging.getLogger("panopticon")


def activity_state(state: WatcherState) -> tuple[str, str | None, bool]:
    # A one-off Check Now must never turn a pause into ongoing productive time.
    if state.mode != UserMode.RUNNING:
        return state.mode.value, None, False
    if state.screen_inactive or state.is_idle:
        return "away", None, False
    if state.monitoring_unavailable or state.verdict == Verdict.NONE:
        return UNKNOWN, None, False
    if state.verdict == Verdict.PRODUCTIVE:
        # The waiting override can allow unrelated browsing. Keep that detail private.
        label = "Waiting for active work" if state.waiting_on_active_work else state.activity
        return state.verdict.value, label, state.waiting_on_active_work
    return state.verdict.value, None, False


class History:
    def __init__(self, path: Path = HISTORY_PATH):
        self.path = path
        self._db: sqlite3.Connection | None = None
        self._current = None
        self._start = 0.0
        self._heartbeat = 0.0
        self._row = None
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.touch(mode=0o600, exist_ok=True)
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS intervals (
                    id INTEGER PRIMARY KEY, start REAL NOT NULL, end REAL NOT NULL,
                    state TEXT NOT NULL, label TEXT, waiting INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_end ON intervals(end);
                CREATE TABLE IF NOT EXISTS reminders (at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS by_time ON reminders(at);
            """)
            # A clean quit writes its exact end. After a crash use the last heartbeat.
            last = self._db.execute("SELECT end FROM intervals ORDER BY id DESC LIMIT 1").fetchone()
            if last:
                self._heartbeat = last[0]
        except (OSError, sqlite3.Error):
            self._disable()

    def _disable(self) -> None:
        # Losing analytics must not disable monitoring or notifications.
        logger.exception("event=history_unavailable")
        if self._db:
            self._db.close()
            self._db = None

    @property
    def available(self) -> bool:
        return self._db is not None

    def record(self, state: WatcherState, *, observed_at: float | None = None) -> None:
        if not self._db:
            return
        now = time.time()
        current = activity_state(state)
        if current == self._current and now - self._heartbeat < HEARTBEAT_SECONDS:
            return
        try:
            with self._db as db:
                if self._row is None and self._heartbeat and self._heartbeat < now:
                    db.execute("INSERT INTO intervals(start,end,state,waiting) VALUES(?,?,?,0)",
                               (self._heartbeat, now, OFF))
                if current != self._current:
                    # Attribute changes to the screenshot or snooze deadline when known.
                    boundary = max(self._start, observed_at or now) if self._row else now
                    if self._row:
                        db.execute("UPDATE intervals SET end=? WHERE id=?", (boundary, self._row))
                    self._row = db.execute(
                        "INSERT INTO intervals(start,end,state,label,waiting) VALUES(?,?,?,?,?)",
                        (boundary, now, *current),
                    ).lastrowid
                    self._start = boundary
                    self._current = current
                else:
                    db.execute("UPDATE intervals SET end=? WHERE id=?", (now, self._row))
                self._heartbeat = now
        except sqlite3.Error:
            self._disable()

    def reminder(self) -> None:
        if self._db:
            try:
                with self._db as db:
                    db.execute("INSERT INTO reminders VALUES(?)", (time.time(),))
            except sqlite3.Error:
                self._disable()

    def close(self) -> None:
        if self._db:
            try:
                with self._db as db:
                    db.execute("UPDATE intervals SET end=? WHERE id=?", (time.time(), self._row))
            except sqlite3.Error:
                self._disable()
            else:
                db.close()
                self._db = None

    def read(self, start: float, end: float, *, include_labels: bool = True) -> dict:
        # A separate read transaction gives the UI a consistent window without the watcher lock.
        if not self.available:
            raise sqlite3.OperationalError("History unavailable")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            now = time.time()
            first = db.execute("SELECT start FROM intervals ORDER BY id LIMIT 1").fetchone()
            rows = db.execute("""
                SELECT start, CASE WHEN id=(SELECT max(id) FROM intervals) THEN ? ELSE end END,
                       state,CASE WHEN ? THEN label END,waiting FROM intervals
                WHERE (end >= ? OR id=(SELECT max(id) FROM intervals)) AND start < ? ORDER BY id
            """, (now, include_labels, start, end)).fetchall()
            reminders = db.execute(
                "SELECT at FROM reminders WHERE at >= ? AND at < ? ORDER BY at", (start, end)
            )
            return dict(first=first[0] if first else now, now=now, rows=rows,
                        reminders=[r[0] for r in reminders])
