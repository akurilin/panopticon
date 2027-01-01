"""Local focus intervals. The watcher serializes writes, the dashboard reads by date."""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from panopticon.policy import UserMode, Verdict, WatcherState
from panopticon.prompts import SOCIAL_ACTIVITY

HISTORY_PATH = Path.home() / "Library/Application Support/Panopticon/history.sqlite3"
HEARTBEAT_SECONDS = 30
OFF = "off"
UNKNOWN = "unknown"
logger = logging.getLogger("panopticon")


def activity_state(state: WatcherState) -> tuple[str, str | None, bool]:
    # A one-off Check Now must never count as ongoing work while stopped or snoozed.
    if state.mode != UserMode.RUNNING:
        return state.mode.value, None, False
    if state.screen_inactive or state.is_idle:
        return "away", None, False
    if state.monitoring_unavailable or state.verdict == Verdict.NONE:
        return UNKNOWN, None, False
    if state.verdict == Verdict.PRODUCTIVE:
        # Hide browsing details while waiting, but keep the generic Social label.
        label = state.activity
        if state.waiting_on_active_work and label != SOCIAL_ACTIVITY:
            label = "Waiting for active work"
        return state.verdict.value, label, state.waiting_on_active_work
    return state.verdict.value, None, False


class History:
    def __init__(self, path: Path = HISTORY_PATH):
        self.path = path
        self._db: sqlite3.Connection | None = None
        self._current = None
        self._start = 0.0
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
        except (OSError, sqlite3.Error):
            self._disable()

    def _disable(self) -> None:
        # Losing analytics must not disable monitoring or notifications.
        logger.exception("event=history_unavailable")
        if self._db:
            self._db.close()
            self._db = None

    def record(self, state: WatcherState, *, observed_at: float | None = None) -> None:
        current = activity_state(state)
        if not self._db or current == self._current:
            return
        # Keep each interval nonnegative if the wall clock moves backwards.
        now = max(self._start, time.time())
        try:
            with self._db as db:
                if self._row is None:
                    # Start at launch, with any gap since the last quit or checkpoint marked off.
                    last = db.execute("SELECT end FROM intervals ORDER BY id DESC LIMIT 1").fetchone()
                    if last and last[0] < now:
                        db.execute("INSERT INTO intervals(start,end,state,waiting) VALUES(?,?,?,0)",
                                   (last[0], now, OFF))
                    boundary = now
                else:
                    boundary = max(self._start, min(observed_at or now, now))
                    db.execute("UPDATE intervals SET end=? WHERE id=?", (boundary, self._row))
                self._row = db.execute(
                    "INSERT INTO intervals(start,end,state,label,waiting) VALUES(?,?,?,?,?)",
                    (boundary, now, *current),
                ).lastrowid
                self._start = boundary
                self._current = current
        except sqlite3.Error:
            self._disable()

    def reminder(self) -> None:
        if self._db:
            try:
                with self._db as db:
                    db.execute("INSERT INTO reminders VALUES(?)", (time.time(),))
            except sqlite3.Error:
                self._disable()

    def checkpoint(self) -> None:
        if self._db:
            try:
                with self._db as db:
                    db.execute("UPDATE intervals SET end=max(start,?) WHERE id=?", (time.time(), self._row))
            except sqlite3.Error:
                self._disable()

    def close(self) -> None:
        self.checkpoint()
        if self._db:
            self._db.close()
            self._db = None

    def read(self, start: float, end: float, *, include_labels: bool = True) -> dict:
        # A separate read transaction gives the UI a consistent window without the watcher lock.
        if not self._db:
            raise sqlite3.OperationalError("History unavailable")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            now = time.time()
            first = db.execute("SELECT start FROM intervals ORDER BY id LIMIT 1").fetchone()
            live = db.execute("SELECT max(id) FROM intervals").fetchone()[0]
            # Split out Social before dropping labels so past and new conversations
            # stay distinct from other work even in week and month summaries.
            intervals = db.execute("""
                SELECT start, CASE WHEN id=? THEN max(start,?) ELSE end END,
                       CASE WHEN state=? AND label=? THEN 'social' ELSE state END,
                       CASE WHEN ? THEN label END, waiting FROM intervals
                WHERE (end > ? OR id=?) AND start < ? ORDER BY id
            """, (live, now, Verdict.PRODUCTIVE, SOCIAL_ACTIVITY, include_labels, start, live, end))
            rows = intervals.fetchall() if include_labels else _merge_productive(intervals)
            reminders = db.execute(
                "SELECT at FROM reminders WHERE at >= ? AND at < ? ORDER BY at", (start, end)
            )
            return dict(first=first[0] if first else now, now=now, rows=rows,
                        reminders=[r[0] for r in reminders])


def _merge_productive(intervals: sqlite3.Cursor) -> list:
    # Daily bars need no label boundaries. Keep waiting time and distraction counts intact.
    rows = []
    previous = None
    for start, end, state, label, waiting in intervals:
        if state == Verdict.PRODUCTIVE and previous == (start, state, waiting):
            start = rows.pop()[0]
        rows.append((start, end, state, label, waiting))
        previous = (end, state, waiting)
    return rows
