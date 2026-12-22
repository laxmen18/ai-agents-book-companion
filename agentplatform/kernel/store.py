"""store.py: the platform's run store (sections 98.6, 98.3.3, 98.5).

`checkpoint` is section 98.6's `commit_step` in SQLite: one transaction
with four parts, the fence (`seq` and `worker_id` as the worker read them),
the events, the effect records (never reopening a completed one), and the
continuation on the work queue (the outbox). A stale worker's commit
updates no row, raises `ConcurrentModification`, and writes nothing.

The rest: claiming by class with the kill switch's exclusions, yielding,
suspension with a resume key and an inbox of the events that wake a run,
cancellation as a durable request, intents written before a call is made,
observations by content hash, sub-task creation by derived id, and the
dead-letter path.
"""
from __future__ import annotations

import asyncio
import dataclasses
import secrets
import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass

from durable import EffectRecord
from agentplatform.memory.assembler import CURRENT as CURRENT_ASSEMBLER
from agentplatform.kernel.runs import (S, SUSPENDED, TERMINAL, Event, RunRecord, RunSpec,
                                       RunState, WorkItem, from_json, to_json)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, agent TEXT, tenant TEXT, product TEXT, class TEXT,
    priority INTEGER DEFAULT 0, status TEXT, machine TEXT, seq INTEGER,
    worker_id TEXT, lease_expires REAL, resume_key TEXT, resume_at REAL,
    cancel_requested_at REAL, cancel_reason TEXT, state TEXT, updated_at REAL,
    reclaims INTEGER DEFAULT 0, parent_id TEXT
);
CREATE TABLE IF NOT EXISTS run_events (
    run_id TEXT, seq INTEGER, kind TEXT, payload TEXT, at REAL, PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS run_effects (
    run_id TEXT, idempotency_key TEXT, step INTEGER, tool TEXT, effect_class TEXT,
    status TEXT, fingerprint TEXT, at REAL, finished_at REAL, result_sha256 TEXT,
    compensation TEXT, PRIMARY KEY (run_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS work_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, class TEXT, not_before REAL,
    priority INTEGER
);
CREATE TABLE IF NOT EXISTS run_inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, kind TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS observations (sha TEXT PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS killswitch (scope TEXT PRIMARY KEY, reason TEXT, at REAL);
CREATE TABLE IF NOT EXISTS dead_letters (run_id TEXT PRIMARY KEY, reason TEXT, at REAL);
CREATE TABLE IF NOT EXISTS run_meta (run_id TEXT PRIMARY KEY, token TEXT, webhook TEXT,
                                     release TEXT);
"""


class ConcurrentModification(Exception):
    pass


class LeaseLost(Exception):
    pass


@dataclass(frozen=True)
class Lease:
    run_id: str
    worker_id: str
    expires_at: float


@dataclass(frozen=True)
class Claim:
    run_id: str
    cls: str
    product: str
    lease: Lease


class PlatformStore:
    def __init__(self, path: str = ":memory:", clock=time.time):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()
        self.clock = clock
        self.kill_at: str | None = None        # crash tests: raise between the commit's parts
        self.commits = 0

    def _x(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args)

    # -- creation ------------------------------------------------------------------------
    async def create(self, spec: RunSpec, *, product: str | None = None) -> RunRecord:
        rs = RunState(run_id=spec.run_id, principal=spec.principal, tenant=spec.tenant,
                      session_id=spec.session_id, goal=spec.goal, inputs=dict(spec.inputs),
                      agent=spec.agent, parent_id=spec.parent_id, depth=spec.depth,
                      started_at=self.clock(), seq=1,
                      assembler_version=CURRENT_ASSEMBLER,        # pinned for the run (100.5)
                      trace_id=secrets.token_hex(16))            # one trace across workers
        now = self.clock()
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if self.db.execute("SELECT 1 FROM runs WHERE run_id=?", (spec.run_id,)).fetchone():
                    self.db.execute("ROLLBACK")          # a derived id that already exists
                    return await self.record(spec.run_id)
                self.db.execute(
                    "INSERT INTO runs (run_id, agent, tenant, product, class, priority, status, "
                    "machine, seq, state, updated_at, parent_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (spec.run_id, spec.agent, spec.tenant, product or spec.agent, spec.cls,
                     spec.priority, "created", S.START.value, 1, to_json(rs), now, spec.parent_id))
                self.db.execute("INSERT INTO run_events VALUES (?,?,?,?,?)",
                                (spec.run_id, 1, "created", json.dumps({"goal": spec.goal}), now))
                self.db.execute("INSERT INTO work_queue (run_id, class, not_before, priority) "
                                "VALUES (?,?,?,?)", (spec.run_id, spec.cls, 0, spec.priority))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return await self.record(spec.run_id)

    async def create_and_enqueue(self, run: RunSpec, token: str, *, cls: str,
                                 webhook: str | None = None) -> RunRecord:
        """The run, its first work item, and its token, together (section 103.1.1)."""
        rec = await self.create(dataclasses.replace(run, cls=cls))
        self._x("INSERT OR REPLACE INTO run_meta VALUES (?,?,?,?)",
                (run.run_id, token, webhook, run.release))
        return rec

    async def create_children(self, parent_id: str, children: list[RunSpec]) -> None:
        """Children inherit the parent's tenant and claim class."""
        tenant, cls = self._x("SELECT tenant, class FROM runs WHERE run_id=?",
                              (parent_id,)).fetchone()
        for c in children:
            await self.create(dataclasses.replace(c, tenant=c.tenant or tenant, cls=cls))

    async def record(self, run_id: str) -> RunRecord:
        r = self._x("SELECT run_id, agent, tenant, status, machine, seq FROM runs WHERE run_id=?",
                    (run_id,)).fetchone()
        return RunRecord(*r)

    # -- claiming ------------------------------------------------------------------------------
    async def claim(self, *, worker_id: str, classes: list[str], exclude_products: set[str],
                    lease_s: float) -> Claim | None:
        now = self.clock()
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for cls in classes:                        # in the scheduler's order
                    row = self.db.execute(
                        "SELECT q.id, q.run_id, r.product FROM work_queue q JOIN runs r USING "
                        "(run_id) WHERE q.class=? AND q.not_before<=? AND (r.worker_id IS NULL "
                        "OR r.lease_expires<?) ORDER BY q.priority DESC, q.id",
                        (cls, now, now)).fetchall()
                    row = next((x for x in row if x[2] not in exclude_products), None)
                    if row:
                        qid, run_id, product = row
                        self.db.execute("DELETE FROM work_queue WHERE id=?", (qid,))
                        seq = self.db.execute("SELECT seq FROM runs WHERE run_id=?",
                                              (run_id,)).fetchone()[0] + 1
                        self.db.execute("UPDATE runs SET worker_id=?, lease_expires=?, seq=?, "
                                        "status='running' WHERE run_id=?",
                                        (worker_id, now + lease_s, seq, run_id))
                        self.db.execute("INSERT INTO run_events VALUES (?,?,?,?,?)",
                                        (run_id, seq, "claimed", json.dumps({"worker": worker_id}),
                                         now))
                        self.db.execute("COMMIT")
                        return Claim(run_id, cls, product, Lease(run_id, worker_id, now + lease_s))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return None

    async def load(self, run_id: str) -> RunState:
        text, seq = self._x("SELECT state, seq FROM runs WHERE run_id=?", (run_id,)).fetchone()
        rs = from_json(text)
        return dataclasses.replace(rs, seq=seq)            # the claim moved seq

    async def events(self, run_id: str) -> list[Event]:
        return [Event(k, json.loads(p), at, s) for s, k, p, at in self._x(
            "SELECT seq, kind, payload, at FROM run_events WHERE run_id=? ORDER BY seq",
            (run_id,)).fetchall()]

    # -- the commit (section 98.6) ------------------------------------------------------------------
    async def checkpoint(self, state: RunState, events: list[Event], *,
                         effects: list[EffectRecord], enqueue: WorkItem | None,
                         expected_seq: int, lease: Lease) -> None:
        status = ("completed" if state.machine is S.ANSWERED else
                  "finished" if state.machine in TERMINAL else
                  "suspended" if state.machine in SUSPENDED else "running")
        now = self.clock()
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                # 1. The fence: the seq this worker read, and this worker.
                n = self.db.execute(
                    "UPDATE runs SET status=?, machine=?, seq=?, resume_key=?, state=?, "
                    "updated_at=? WHERE run_id=? AND seq=? AND worker_id=?",
                    (status, state.machine.value, state.seq, state.resume_key, to_json(state), now,
                     state.run_id, expected_seq, lease.worker_id)).rowcount
                if n == 0:
                    raise ConcurrentModification(f"{state.run_id}: seq {expected_seq} by "
                                                 f"{lease.worker_id} is no longer current")
                self._maybe_die("after_fence")
                # 2. Events, append-only.
                for e in events:
                    self.db.execute("INSERT INTO run_events VALUES (?,?,?,?,?)",
                                    (state.run_id, e.seq, e.kind, json.dumps(e.data, default=str),
                                     e.at))
                self._maybe_die("after_events")
                # 3. Effect records; never reopen a completed one.
                for r in effects:
                    self.db.execute(
                        "INSERT INTO run_effects VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT (run_id, idempotency_key) DO UPDATE SET status=excluded.status, "
                        "finished_at=excluded.finished_at, result_sha256=excluded.result_sha256 "
                        "WHERE run_effects.status <> 'ok'",
                        (r.run_id, r.idempotency_key, r.step, r.tool, r.effect_class, r.status,
                         r.fingerprint, r.at, r.finished_at, r.result_sha256, r.compensation))
                self._maybe_die("after_effects")
                # 4. The continuation, in the same transaction (the outbox).
                self.db.execute("DELETE FROM work_queue WHERE run_id=?", (state.run_id,))
                if enqueue is not None:
                    self.db.execute("INSERT INTO work_queue (run_id, class, not_before, priority) "
                                    "VALUES (?,?,?,?)", (enqueue.run_id, enqueue.cls,
                                                         enqueue.not_before, enqueue.priority))
                self._maybe_die("before_commit")
                self.db.execute("COMMIT")
                self.commits += 1
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        if state.machine in TERMINAL and state.parent_id:
            await self._child_finished(state.parent_id)

    async def _child_finished(self, parent_id: str) -> None:
        """The last child to finish wakes the parent (section 40.5)."""
        kids = self._x("SELECT machine, state FROM runs WHERE parent_id=?", (parent_id,)).fetchall()
        if kids and all(S(m) in TERMINAL for m, _ in kids):
            summaries = []
            for m, st in kids:
                rs = from_json(st)
                summaries.append(f"{rs.goal}: {(rs.answer or rs.note or m)[:400]}")
            await self.fire(f"children:{parent_id}", "children_done", summaries=summaries)

    def wake(self, run_id: str) -> None:
        """Something the run waits on changed (an approval was decided)."""
        row = self._x("SELECT class, priority FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row:
            self._enqueue_once(run_id, row[0], 0, row[1])

    def _maybe_die(self, point: str) -> None:
        if self.kill_at == point:
            self.kill_at = None
            raise SimulatedCrash(point)

    # -- effects -------------------------------------------------------------------------------
    async def write_intent(self, rec: EffectRecord) -> EffectRecord:
        """Durable before the call; an existing record for the key wins."""
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO run_effects VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (rec.run_id, rec.idempotency_key, rec.step, rec.tool, rec.effect_class,
                             "intent", rec.fingerprint, rec.at, None, None, rec.compensation))
            row = self.db.execute("SELECT * FROM run_effects WHERE run_id=? AND idempotency_key=?",
                                  (rec.run_id, rec.idempotency_key)).fetchone()
        return _effect(row)

    async def finish_effect(self, run_id: str, key: str, status: str, sha: str) -> EffectRecord:
        """The effect's outcome, held for the commit; also written now (an
        intent marked done twice is harmless, a done effect is never reopened)."""
        with self.lock:
            self.db.execute("UPDATE run_effects SET status=?, finished_at=?, result_sha256=? "
                            "WHERE run_id=? AND idempotency_key=? AND status <> 'ok'",
                            (status, self.clock(), sha, run_id, key))
            row = self.db.execute("SELECT * FROM run_effects WHERE run_id=? AND idempotency_key=?",
                                  (run_id, key)).fetchone()
        return _effect(row)

    async def effects(self, run_id: str) -> list[EffectRecord]:
        return [_effect(r) for r in self._x("SELECT * FROM run_effects WHERE run_id=?",
                                            (run_id,)).fetchall()]

    async def put_observation(self, text: str) -> str:
        sha = hashlib.sha256(text.encode()).hexdigest()
        self._x("INSERT OR IGNORE INTO observations VALUES (?,?)", (sha, text))
        return sha

    async def observation(self, sha: str) -> str:
        row = self._x("SELECT text FROM observations WHERE sha=?", (sha,)).fetchone()
        return row[0] if row else ""

    # -- suspension, wake-ups, cancellation -------------------------------------------------------
    async def fire(self, resume_key: str, kind: str, **payload) -> list[str]:
        """Something a suspended run waits on happened: put the event in its
        inbox and make it claimable."""
        rows = self._x("SELECT run_id, class, priority FROM runs WHERE resume_key=?",
                       (resume_key,)).fetchall()
        for run_id, cls, prio in rows:
            self._x("INSERT INTO run_inbox (run_id, kind, payload) VALUES (?,?,?)",
                    (run_id, kind, json.dumps(payload)))
            self._enqueue_once(run_id, cls, payload.get("not_before", 0), prio)
        return [r[0] for r in rows]

    async def take_inbox(self, run_id: str) -> Event | None:
        with self.lock:
            row = self.db.execute("SELECT id, kind, payload FROM run_inbox WHERE run_id=? "
                                  "ORDER BY id LIMIT 1", (run_id,)).fetchone()
            if row:
                self.db.execute("DELETE FROM run_inbox WHERE id=?", (row[0],))
        return Event(row[1], json.loads(row[2]), self.clock()) if row else None

    async def request_cancel(self, run_id: str, reason: str) -> None:
        with self.lock:
            self.db.execute("UPDATE runs SET cancel_requested_at=?, cancel_reason=? WHERE run_id=?",
                            (self.clock(), reason, run_id))
            st = self.db.execute("SELECT status, class, priority FROM runs WHERE run_id=?",
                                 (run_id,)).fetchone()
        if st and st[0] == "suspended":                  # a waiting run must wake to cancel
            self._enqueue_once(run_id, st[1], 0, st[2])

    async def cancel_requested(self, run_id: str) -> str | None:
        row = self._x("SELECT cancel_reason FROM runs WHERE run_id=? AND cancel_requested_at IS "
                      "NOT NULL", (run_id,)).fetchone()
        return row[0] if row else None

    async def yield_run(self, claim: Claim, not_before: float = 0) -> None:
        cls, prio = self._x("SELECT class, priority FROM runs WHERE run_id=?",
                            (claim.run_id,)).fetchone()
        self._enqueue_once(claim.run_id, cls, not_before, prio)

    def _enqueue_once(self, run_id: str, cls: str, not_before: float, prio: int) -> None:
        with self.lock:
            if not self.db.execute("SELECT 1 FROM work_queue WHERE run_id=?", (run_id,)).fetchone():
                self.db.execute("INSERT INTO work_queue (run_id, class, not_before, priority) "
                                "VALUES (?,?,?,?)", (run_id, cls, not_before, prio))

    async def release(self, claim: Claim) -> None:
        self._x("UPDATE runs SET worker_id=NULL, lease_expires=NULL WHERE run_id=? AND worker_id=?",
                (claim.run_id, claim.lease.worker_id))

    async def renew(self, lease: Lease, lease_s: float) -> Lease:
        n = self._x("UPDATE runs SET lease_expires=? WHERE run_id=? AND worker_id=?",
                    (self.clock() + lease_s, lease.run_id, lease.worker_id)).rowcount
        if n == 0:
            raise LeaseLost(lease.run_id)
        return Lease(lease.run_id, lease.worker_id, self.clock() + lease_s)

    async def fail_or_dlq(self, claim: Claim, error: Exception) -> None:
        self._x("INSERT OR REPLACE INTO dead_letters VALUES (?,?,?)",
                (claim.run_id, f"{type(error).__name__}: {error}", self.clock()))
        self._x("UPDATE runs SET status='dead_letter' WHERE run_id=?", (claim.run_id,))

    # -- the kill switch -------------------------------------------------------------------------------
    def halt(self, scope: str, reason: str) -> None:
        """scope: "platform" or a product's name."""
        self._x("INSERT OR REPLACE INTO killswitch VALUES (?,?,?)", (scope, reason, self.clock()))

    def resume_scope(self, scope: str) -> None:
        self._x("DELETE FROM killswitch WHERE scope=?", (scope,))

    def halted(self) -> set[str]:
        return {r[0] for r in self._x("SELECT scope FROM killswitch").fetchall()}

    def runs(self, **where) -> list[tuple]:
        sql = "SELECT run_id, machine, status FROM runs"
        if where:
            sql += " WHERE " + " AND ".join(f"{k}=?" for k in where)
        return self._x(sql, tuple(where.values())).fetchall()

    def queued(self) -> int:
        return self._x("SELECT COUNT(*) FROM work_queue").fetchone()[0]


class SimulatedCrash(BaseException):
    """A process dying mid-commit: not an error the worker loop may catch."""
    pass


def _effect(row) -> EffectRecord:
    (run_id, key, step, tool, cls, status, fp, at, finished, sha, comp) = row
    return EffectRecord(run_id=run_id, step=step, tool=tool, fingerprint=fp, idempotency_key=key,
                        effect_class=cls, at=at, status=status, finished_at=finished,
                        result_sha256=sha, compensation=comp)


class KillSwitch:
    def __init__(self, store: PlatformStore):
        self.store = store

    async def platform_halted(self) -> bool:
        return "platform" in self.store.halted()

    async def halted(self) -> set[str]:
        return self.store.halted() - {"platform"}

    async def product_halted(self, product: str) -> bool:
        h = self.store.halted()
        return product in h or "platform" in h
