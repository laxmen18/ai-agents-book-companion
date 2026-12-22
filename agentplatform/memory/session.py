"""session.py: the session store (section 100.1).

A session connects the runs of one conversation. Each run reads it at start
and appends at the end: the user's message, the answer, and the facts the run
pinned. Intermediate steps stay in the run's own events. Turns carry the
permission tags of what they were built from, and a later reader without
one of those permissions gets a note in place of the turn. Compaction runs
between turns, never inside one, and a summary records the hash of what it
summarised, so it can always be rebuilt from the turns themselves.

Postgres's `uuid`, `jsonb`, `text[]` are TEXT holding JSON here.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS session_turns (
    session_id   TEXT    NOT NULL,
    turn         INTEGER NOT NULL,
    run_id       TEXT    NOT NULL,
    principal    TEXT    NOT NULL,
    role         TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content      TEXT    NOT NULL,
    pinned       TEXT    NOT NULL DEFAULT '[]',
    perm_tags    TEXT    NOT NULL DEFAULT '[]',
    tokens       INTEGER NOT NULL,
    created_at   REAL    NOT NULL,
    PRIMARY KEY (session_id, turn)
);
CREATE TABLE IF NOT EXISTS session_summaries (
    session_id   TEXT    NOT NULL,
    through_turn INTEGER NOT NULL,
    summary      TEXT    NOT NULL,
    source_hash  TEXT    NOT NULL,
    created_at   REAL    NOT NULL,
    PRIMARY KEY (session_id, through_turn)
);
"""

WITHHELD = "[an earlier answer used material you do not have access to; it is not shown]"


def tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass(frozen=True)
class Turn:
    turn: int
    run_id: str
    role: str
    content: str
    pinned: tuple[str, ...]
    perm_tags: frozenset[str]
    tokens: int


@dataclass(frozen=True)
class SessionView:
    """What a run reads: the latest summary, the turns after it, every pinned
    fact (verbatim, never summarised away), and how many turns were withheld."""
    session_id: str
    summary: str | None
    through_turn: int
    turns: tuple[Turn, ...]
    pinned: tuple[str, ...]
    withheld: int = 0

    def segment_tokens(self) -> int:
        return (tokens(self.summary) if self.summary else 0) + sum(t.tokens for t in self.turns)


class SessionStore:
    def __init__(self, path: str = ":memory:", *, threshold_tokens: int = 12_000,
                 keep_verbatim: int = 4, clock: Callable[[], float] = time.time):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.threshold, self.keep_verbatim, self.clock = threshold_tokens, keep_verbatim, clock
        self.compaction_queue: list[str] = []

    def append(self, session_id: str, run_id: str, principal: str, role: str, content: str, *,
               pinned=(), perm_tags=()) -> int:
        with self.lock:
            n = self.db.execute("SELECT COALESCE(MAX(turn), 0) FROM session_turns "
                                "WHERE session_id=?", (session_id,)).fetchone()[0] + 1
            self.db.execute("INSERT INTO session_turns VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (session_id, n, run_id, principal, role, content,
                             json.dumps(list(pinned)), json.dumps(sorted(perm_tags)),
                             tokens(content), self.clock()))
        if self.raw_tokens(session_id) > self.threshold and session_id not in self.compaction_queue:
            self.compaction_queue.append(session_id)        # a job, after the run ends
        return n

    def _turns(self, session_id: str, after: int = 0) -> list[Turn]:
        with self.lock:
            rows = self.db.execute(
                "SELECT turn, run_id, role, content, pinned, perm_tags, tokens FROM session_turns "
                "WHERE session_id=? AND turn>? ORDER BY turn", (session_id, after)).fetchall()
        return [Turn(t, r, role, c, tuple(json.loads(p)), frozenset(json.loads(g)), k)
                for t, r, role, c, p, g, k in rows]

    def raw_tokens(self, session_id: str) -> int:
        return sum(t.tokens for t in self._turns(session_id))

    def read(self, session_id: str, permissions: frozenset[str] | None) -> SessionView:
        """`permissions` None: every turn, with its tags, for a caller that filters itself."""
        with self.lock:
            row = self.db.execute("SELECT through_turn, summary FROM session_summaries "
                                  "WHERE session_id=? ORDER BY through_turn DESC LIMIT 1",
                                  (session_id,)).fetchone()
        through, summary = row if row else (0, None)
        all_turns = self._turns(session_id)
        pinned = tuple(p for t in all_turns for p in t.pinned)
        shown, withheld = [], 0
        for t in all_turns:
            if t.turn <= through:
                continue
            if permissions is not None and t.perm_tags - permissions:
                withheld += 1
                t = Turn(t.turn, t.run_id, t.role, WITHHELD, (), frozenset(), tokens(WITHHELD))
            shown.append(t)
        if summary and permissions is not None and \
                self._summary_tags(session_id, through) - permissions:
            summary = WITHHELD
        return SessionView(session_id, summary, through, tuple(shown), pinned, withheld)

    def _summary_tags(self, session_id: str, through: int) -> frozenset[str]:
        tags: set[str] = set()
        for t in self._turns(session_id):
            if t.turn <= through:
                tags |= t.perm_tags
        return frozenset(tags)

    def compact(self, session_id: str, summarise: Callable[[list[Turn], str | None], str]) -> int:
        """Summarise everything but the last `keep_verbatim` turns. Never a
        summary of a summary (section 92.8.1): the summariser is given the
        original turns, and the previous summary only as a hint."""
        turns = self._turns(session_id)
        if len(turns) <= self.keep_verbatim:
            return 0
        through = turns[-self.keep_verbatim - 1].turn
        covered = [t for t in turns if t.turn <= through]
        source_hash = hashlib.sha256(json.dumps(
            [(t.turn, t.content) for t in covered]).encode()).hexdigest()
        text = summarise(covered, None)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO session_summaries VALUES (?,?,?,?,?)",
                            (session_id, through, text, source_hash, self.clock()))
        if session_id in self.compaction_queue:
            self.compaction_queue.remove(session_id)
        return through

    def verify_summary(self, session_id: str, through: int) -> bool:
        """Does the summary still describe the turns it claims to?"""
        with self.lock:
            row = self.db.execute("SELECT source_hash FROM session_summaries WHERE session_id=? "
                                  "AND through_turn=?", (session_id, through)).fetchone()
        covered = [t for t in self._turns(session_id) if t.turn <= through]
        return bool(row) and row[0] == hashlib.sha256(json.dumps(
            [(t.turn, t.content) for t in covered]).encode()).hexdigest()

    def expire(self, older_than_s: float) -> int:
        """Retention: delete sessions whose last turn is older than the limit."""
        cutoff = self.clock() - older_than_s
        with self.lock:
            dead = [r[0] for r in self.db.execute(
                "SELECT session_id FROM session_turns GROUP BY session_id "
                "HAVING MAX(created_at) < ?", (cutoff,))]
            for s in dead:
                self.db.execute("DELETE FROM session_turns WHERE session_id=?", (s,))
                self.db.execute("DELETE FROM session_summaries WHERE session_id=?", (s,))
        return len(dead)
