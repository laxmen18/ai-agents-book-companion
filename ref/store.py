"""store.py: the state store of sections 38.5 and 39.3.3, on SQLite.

The book prints the schema and three statements for Postgres. These are the
same tables and the same statements in SQLite's dialect, so the repository
runs with the standard library alone. What carries the guarantees is the
same in both:

  * one transaction per transition (events, run row, effect records);
  * the run row is updated only WHERE seq is the one we read AND the
    worker still holds the lease (optimistic concurrency plus fencing);
  * the effect ledger's primary key is (run_id, idempotency_key), and an
    upsert never reopens a completed effect.

The seven kill points of section 39.8 are raised from here, because the
store is where every durable boundary is crossed.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import threading
from contextlib import contextmanager
from enum import Enum
from typing import Any

import durable
from durable import (ArtifactRef, ConcurrentModification, EffectRecord, Event, Fact,
                     Lease, LeaseLost, PinnedFacts, Resume, RunState, RunStatus, Spend,
                     checkpoint_hook, now)
from machine import S
from model import Message, ToolCall

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id          TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL,
    session_id      TEXT,
    principal       TEXT NOT NULL,
    status          TEXT NOT NULL,
    machine         TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    snapshot_seq    INTEGER NOT NULL DEFAULT 0,
    schema_version  INTEGER NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 0,
    resume_at       REAL,
    resume_key      TEXT,
    worker_id       TEXT,
    lease_expires   REAL,
    reclaims        INTEGER NOT NULL DEFAULT 0,
    yielded_at      REAL,                -- section 40.4: when it last gave a worker back
    cancel_requested_at REAL,            -- section 41.4: asked to stop, and when
    cancel_reason   TEXT,
    tenant_id       TEXT NOT NULL DEFAULT '',     -- section 42.3.2
    class           TEXT NOT NULL DEFAULT 'batch', -- section 42.3.1
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_claimable ON runs (priority DESC, created_at)
    WHERE status IN ('created', 'suspended', 'running');
CREATE INDEX IF NOT EXISTS runs_by_resume_key ON runs (resume_key)
    WHERE resume_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS run_events (
    run_id     TEXT NOT NULL REFERENCES runs(run_id),
    seq        INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,
    at         REAL NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS run_snapshots (
    run_id     TEXT NOT NULL REFERENCES runs(run_id),
    seq        INTEGER NOT NULL,
    state      TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS run_effects (
    run_id           TEXT NOT NULL,
    idempotency_key  TEXT NOT NULL,
    step             INTEGER NOT NULL,
    tool             TEXT NOT NULL,
    effect_class     TEXT NOT NULL,
    status           TEXT NOT NULL,
    fingerprint      TEXT NOT NULL,
    at               REAL NOT NULL,
    finished_at      REAL,
    result_sha256    TEXT,
    PRIMARY KEY (run_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS effects_dangling ON run_effects (at) WHERE status = 'intent';

CREATE TABLE IF NOT EXISTS blobs (sha256 TEXT PRIMARY KEY, body TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS tenant_usage (
    tenant_id   TEXT PRIMARY KEY,
    state_bytes INTEGER NOT NULL DEFAULT 0       -- section 42.7: durable bytes written
);
"""

# --- JSON codec: dataclasses and enums survive the round trip ---------------------------
_TYPES = {c.__name__: c for c in (Message, ToolCall, Spend, Resume, ArtifactRef, Fact,
                                  PinnedFacts)}
_ENUMS = {c.__name__: c for c in (S, RunStatus)}


def encode(o: Any) -> Any:
    if isinstance(o, Enum):
        return {"__enum__": type(o).__name__, "v": o.value}
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {"__t__": type(o).__name__,
                **{f.name: encode(getattr(o, f.name)) for f in dataclasses.fields(o)}}
    if isinstance(o, dict):
        return {k: encode(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [encode(v) for v in o]
    return o


def decode(o: Any) -> Any:
    if isinstance(o, dict):
        if "__enum__" in o:
            return _ENUMS[o["__enum__"]](o["v"])
        if "__t__" in o:
            cls = _TYPES[o["__t__"]]
            return cls(**{k: decode(v) for k, v in o.items() if k != "__t__"})
        return {k: decode(v) for k, v in o.items()}
    if isinstance(o, list):
        return [decode(v) for v in o]
    return o


def dumps(o: Any) -> str:
    return json.dumps(encode(o), separators=(",", ":"))


def _row_fields(s: RunState) -> tuple:
    return (s.status.value, s.machine.value, s.seq,
            s.resume.at if s.resume else None, s.resume.key if s.resume else None)


class SqliteBlobs:
    def __init__(self, store: "SqliteStateStore"):
        self.store = store

    def put(self, text: str) -> str:
        key = durable.sha256(text.encode()).hexdigest()
        with self.store.lock:
            cur = self.store.db.execute(
                "INSERT OR IGNORE INTO blobs (sha256, body) VALUES (?, ?)", (key, text))
        if cur.rowcount:
            self.store.written["blobs"] += len(text)
        return key

    def get(self, key: str | None) -> str | None:
        if not key:
            return None
        with self.store.lock:
            row = self.store.db.execute("SELECT body FROM blobs WHERE sha256 = ?",
                                        (key,)).fetchone()
        return row[0] if row else None

    def drop(self, key: str) -> None:
        self.store.db.execute("DELETE FROM blobs WHERE sha256 = ?", (key,))


class _Tx:
    """Collects one transition's writes and applies them in a single
    database transaction when the block exits."""

    def __init__(self):
        self.events: list[tuple[str, Event]] = []
        self.row: tuple[RunState, int, Lease] | None = None
        self.effects: list[EffectRecord] = []

    def append_events(self, run_id: str, events: list[Event]) -> None:
        self.events += [(run_id, e) for e in events]

    def update_run_row(self, s: RunState, *, expected_seq: int, lease: Lease) -> None:
        self.row = (s, expected_seq, lease)

    def upsert_effect(self, rec: EffectRecord) -> None:
        self.effects.append(rec)


class _Rows:
    """A statement's results, read in full while the lock was held."""
    def __init__(self, cur):
        self._rows = cur.fetchall() if cur.description else []
        self.rowcount, self.lastrowid, self.description = cur.rowcount, cur.lastrowid, cur.description

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class _LockedDB:
    """One sqlite3 connection shared by worker threads. Every statement
    runs under the store's lock and returns its rows already fetched, so
    two threads never use the connection at once, and a read never sees
    another thread's transaction half-done (the lock is held for the
    whole of `_atomic`). Without this, Chapter 42's worker test failed
    about one run in two with sqlite3.InterfaceError."""
    def __init__(self, conn, lock):
        self._conn, self._lock = conn, lock

    def execute(self, sql, params=()):
        with self._lock:
            return _Rows(self._conn.execute(sql, params))

    def executemany(self, sql, seq):
        with self._lock:
            return _Rows(self._conn.executemany(sql, seq))

    def executescript(self, script):
        with self._lock:
            return self._conn.executescript(script)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class SqliteStateStore:
    def __init__(self, path: str = ":memory:", install_blobs: bool = True):
        self.lock = threading.RLock()        # Chapter 40's pool threads read blobs
        self.db = _LockedDB(sqlite3.connect(path, isolation_level=None,
                                            check_same_thread=False), self.lock)
        self.db.executescript(SCHEMA)
        self.written = {"events": 0, "snapshots": 0, "effects": 0, "blobs": 0, "rows": 0}
        self.blobs = SqliteBlobs(self)
        if install_blobs:
            durable.BLOBS = self.blobs

    # -- creation and claiming ---------------------------------------------------
    def create(self, run: RunState, *, priority: int = 0, tenant: str = "",
               cls: str = "batch", not_before: float | None = None) -> str:
        """`not_before` defers a new run (section 42.4.2): it exists, and
        nobody may claim it until then."""
        sets, merges = durable._changes(RunState.empty(run.run_id), run)
        e = Event("created", now(), {"set": sets, **({"merge": merges} if merges else {})}, 1)
        run.seq = 1
        with self._atomic():
            self.db.execute(
                "INSERT INTO runs (run_id, task_id, session_id, principal, status, machine, "
                " seq, schema_version, priority, created_at, updated_at, tenant_id, class, "
                " resume_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run.run_id, run.task_id, run.session_id, run.principal, run.status.value,
                 run.machine.value, 1, run.schema_version, priority, now(), now(), tenant, cls,
                 not_before))
            self._insert_events(run.run_id, [e])
        return run.run_id

    def claim_next(self, worker_id: str, ttl_s: float, run_id: str | None = None, *,
                   classes: tuple[str, ...] | None = None, at_cap=None) -> str | None:
        """Section 38.5's claim: created, or suspended with its trigger
        fired, or running under an expired lease. The claim is recorded as
        an event, so the log says who held the run and when.

        Chapter 42 adds two filters, both applied here, where they are
        atomic with the claim: the queue classes this worker serves, and
        the tenants that already hold as many workers as they may
        (`at_cap` is called inside the transaction and returns their ids)."""
        t = now()
        with self._atomic():
            wanted = "" if classes is None else \
                " AND class IN (%s) " % ",".join("?" * len(classes))
            capped = sorted(at_cap()) if at_cap else []
            barred = "" if not capped else \
                " AND tenant_id NOT IN (%s) " % ",".join("?" * len(capped))
            row = self.db.execute(
                "SELECT run_id, status, seq, reclaims FROM runs "
                "WHERE ((status = 'created' AND (resume_at IS NULL OR resume_at <= ?)) "
                "    OR (status = 'suspended' AND resume_at IS NOT NULL AND resume_at <= ?) "
                "    OR (status = 'running' AND lease_expires < ?)) "
                "  AND (? IS NULL OR run_id = ?) " + wanted + barred +
                # Priority, then fairness, then age (section 40.4): among equals,
                # the run that gave its worker back longest ago goes first, and
                # one that has never held a worker goes before all of them.
                "ORDER BY priority DESC, COALESCE(yielded_at, 0), created_at LIMIT 1",
                (t, t, t, run_id, run_id, *(classes or ()), *capped)).fetchone()
            if row is None:
                return None
            rid, status, seq, reclaims = row
            sets: dict[str, Any] = {}
            if status != "running":
                sets["status"] = RunStatus.RUNNING
            else:                                   # its worker died holding it
                reclaims += 1
                sets["reclaims"] = reclaims
            self.db.execute(
                "UPDATE runs SET status='running', worker_id=?, lease_expires=?, seq=?, "
                " reclaims=?, resume_at=NULL, updated_at=? WHERE run_id=?",
                (worker_id, t + ttl_s, seq + 1, reclaims, t, rid))
            self._insert_events(rid, [Event("claimed", t, {"set": sets, "worker": worker_id},
                                            seq + 1)])
        return rid

    def yield_run(self, run_id: str, worker_id: str, not_before: float = 0.0) -> bool:
        """Give the worker back although the run could continue (40.4). The
        run is suspended and claimable at once, or after `not_before`
        seconds (42.5: the quota cannot afford its next turn yet); what
        changes is its place in the queue. Fenced like every other write: a
        worker that has lost the run cannot yield it."""
        t = now()
        with self._atomic():
            row = self.db.execute(
                "SELECT seq FROM runs WHERE run_id=? AND worker_id=? AND status='running'",
                (run_id, worker_id)).fetchone()
            if row is None:
                return False
            self.db.execute(
                "UPDATE runs SET status='suspended', resume_at=?, yielded_at=?, seq=?, "
                " worker_id=NULL, updated_at=? WHERE run_id=?",
                (t + not_before, t, row[0] + 1, t, run_id))
            self._insert_events(run_id, [Event("yielded", t, {
                "set": {"status": RunStatus.SUSPENDED}, "worker": worker_id}, row[0] + 1)])
        return True

    # -- cancellation (section 41.4) ------------------------------------------------
    def request_cancel(self, run_id: str, reason: str) -> str:
        """Ask a run to stop. Durable, and any process may ask. A run nobody
        holds is cancelled here and now; a run a worker holds is marked, and
        stays RUNNING until that worker reaches a point where it can stop,
        which is what a status page should show: asked to stop at such a
        time, still finishing. Returns the status the run was left in."""
        t = now()
        with self._atomic():
            row = self.db.execute("SELECT status, seq FROM runs WHERE run_id=?",
                                  (run_id,)).fetchone()
            if row is None or row[0] in ("completed", "failed", "cancelled"):
                return row[0] if row else "unknown"
            self.db.execute("UPDATE runs SET cancel_requested_at=?, cancel_reason=? "
                            "WHERE run_id=? AND cancel_requested_at IS NULL",
                            (t, reason, run_id))
            if row[0] == "running":
                return "running"                # its worker will see the request
            self.db.execute("UPDATE runs SET status='cancelled', seq=?, resume_at=NULL, "
                            "resume_key=NULL, updated_at=? WHERE run_id=?",
                            (row[1] + 1, t, run_id))
            self._insert_events(run_id, [Event("cancelled", t, {"set": {
                "status": RunStatus.CANCELLED, "note": reason, "resume": None}}, row[1] + 1)])
        return "cancelled"

    def cancel_requested(self, run_id: str) -> str | None:
        with self.lock:                     # read from a step's watcher, too
            row = self.db.execute("SELECT cancel_reason FROM runs WHERE run_id=? "
                                  "AND cancel_requested_at IS NOT NULL", (run_id,)).fetchone()
        return (row[0] or "cancelled") if row else None

    def cancel_run(self, state: RunState, lease: Lease, reason: str) -> RunState:
        """The worker's side: the transition to CANCELLED, fenced like any
        other. The effect ledger is untouched; it already says what the run
        did, including anything it finished after being asked to stop."""
        e = Event("cancelled", now(), {"set": {"status": RunStatus.CANCELLED, "note": reason,
                                               "resume": None}}, state.seq + 1)
        with self._atomic():
            n = self.db.execute(
                "UPDATE runs SET status='cancelled', seq=?, resume_at=NULL, resume_key=NULL, "
                " worker_id=NULL, updated_at=? WHERE run_id=? AND seq=? AND worker_id=?",
                (e.seq, now(), state.run_id, state.seq, lease.worker_id)).rowcount
            if n != 1:
                raise ConcurrentModification(state.run_id, expected_seq=state.seq)
            self._insert_events(state.run_id, [e])
        return durable.apply_event(state, e)

    def release_lease(self, run_id: str, worker_id: str) -> bool:
        """A worker that is stopping gives back what it holds (42.2.1), so
        that the lease's full length is the price of a crash and not of
        every deploy. The run becomes claimable at once and keeps its place
        in the queue. It is NOT left to expire: an expired lease counts as
        a reclaim, and four deploys would make a healthy run look like
        poison. A no-op for a run this worker no longer holds."""
        t = now()
        with self._atomic():
            row = self.db.execute(
                "SELECT seq FROM runs WHERE run_id=? AND worker_id=? AND status='running'",
                (run_id, worker_id)).fetchone()
            if row is None:
                return False
            self.db.execute(
                "UPDATE runs SET status='suspended', resume_at=?, seq=?, worker_id=NULL, "
                " updated_at=? WHERE run_id=?", (t, row[0] + 1, t, run_id))
            self._insert_events(run_id, [Event("released", t, {
                "set": {"status": RunStatus.SUSPENDED}, "worker": worker_id}, row[0] + 1)])
        return True

    def waiting(self, *, above: int | None = None, at: int | None = None) -> int:
        """Claimable runs with priority above `above`, or exactly `at`."""
        t = now()
        return self.db.execute(
            "SELECT COUNT(*) FROM runs "
            "WHERE ((status = 'created' AND (resume_at IS NULL OR resume_at <= ?)) "
            "  OR (status = 'suspended' AND resume_at IS NOT NULL AND resume_at <= ?) "
            "  OR (status = 'running' AND lease_expires < ?)) "
            " AND ((? IS NOT NULL AND priority > ?) OR (? IS NOT NULL AND priority = ?))",
            (t, t, t, above, above, at, at)).fetchone()[0]

    def lease_for(self, run_id: str, worker_id: str) -> Lease:
        row = self.db.execute(
            "SELECT lease_expires FROM runs WHERE run_id=? AND worker_id=? AND status='running' "
            "AND lease_expires > ?", (run_id, worker_id, now())).fetchone()
        if row is None:
            raise LeaseLost(run_id)
        return Lease(run_id, worker_id, row[0])

    def renew(self, lease: Lease, ttl_s: float) -> Lease:
        """Called from the worker loop between transitions (38.4)."""
        t = now()
        with self.lock:                     # a heartbeat thread calls this (42.2)
            cur = self.db.execute(
                "UPDATE runs SET lease_expires=? WHERE run_id=? AND worker_id=? "
                "AND lease_expires > ?", (t + ttl_s, lease.run_id, lease.worker_id, t))
        if cur.rowcount != 1:
            raise LeaseLost(lease.run_id)
        return dataclasses.replace(lease, expires_at=t + ttl_s)

    def fire(self, resume_key: str) -> list[str]:
        """A trigger delivered: the runs waiting on this key become claimable."""
        ids = [r[0] for r in self.db.execute(
            "SELECT run_id FROM runs WHERE resume_key=? AND status='suspended'", (resume_key,))]
        self.db.execute("UPDATE runs SET resume_at=? WHERE resume_key=? AND status='suspended'",
                        (now(), resume_key))
        return ids

    def expire_leases(self) -> None:
        """Testing aid: what the passage of one lease TTL does after a crash."""
        self.db.execute("UPDATE runs SET lease_expires = 0 WHERE status = 'running'")

    def release(self, run_id: str) -> None:
        """Make a human-suspended run claimable again, after its unresolved
        effect has been settled by a person."""
        self.db.execute("UPDATE runs SET resume_at=? WHERE run_id=? AND status='suspended'",
                        (now(), run_id))

    # -- reading -------------------------------------------------------------------
    def latest_snapshot(self, run_id: str) -> tuple[dict | None, int]:
        row = self.db.execute("SELECT seq, state FROM run_snapshots WHERE run_id=? "
                              "ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
        if row is None:
            return None, 0
        raw = json.loads(row[1])
        return {k: decode(v) for k, v in raw.items()}, row[0]

    def events_since(self, run_id: str, seq: int) -> list[Event]:
        return [Event(kind, at, decode(json.loads(payload)), s) for s, kind, payload, at in
                self.db.execute("SELECT seq, kind, payload, at FROM run_events "
                                "WHERE run_id=? AND seq>? ORDER BY seq", (run_id, seq))]

    def events(self, run_id: str) -> list[Event]:
        return self.events_since(run_id, 0)

    def effects(self, run_id: str) -> list[EffectRecord]:
        return [EffectRecord(run_id=r[0], idempotency_key=r[1], step=r[2], tool=r[3],
                             effect_class=r[4], status=r[5], fingerprint=r[6], at=r[7],
                             finished_at=r[8], result_sha256=r[9])
                for r in self.db.execute(
                    "SELECT run_id, idempotency_key, step, tool, effect_class, status, "
                    "fingerprint, at, finished_at, result_sha256 FROM run_effects "
                    "WHERE run_id=? ORDER BY rowid", (run_id,))]

    def row(self, run_id: str) -> dict:
        cur = self.db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,))
        return dict(zip([c[0] for c in cur.description], cur.fetchone()))

    # -- writing -------------------------------------------------------------------
    def checkpoint(self, state: RunState, lease: Lease) -> None:
        """Write the effect ledger for the current step, fenced by the
        lease. This is the intent write and the outcome write of 39.3.1; it
        appends nothing to the event log and never rewrites the state."""
        recs = [r for r in state.effects if r.step == state.step]
        intent = any(r.status == "intent" for r in recs)
        checkpoint_hook("before_intent_checkpoint" if intent
                        else "after_effect_before_outcome", state.step)
        with self._atomic():
            cur = self.db.execute(
                "UPDATE runs SET updated_at=? WHERE run_id=? AND worker_id=? "
                "AND lease_expires > ?", (now(), state.run_id, lease.worker_id, now()))
            if cur.rowcount != 1:
                raise LeaseLost(state.run_id)       # checked BEFORE the effect (38.4)
            for rec in recs:
                self._upsert_effect(rec)
        checkpoint_hook("after_intent_before_effect" if intent
                        else "after_outcome_before_transition", state.step)

    @contextmanager
    def transaction(self):
        tx = _Tx()
        yield tx
        state, expected_seq, lease = tx.row
        checkpoint_hook("after_transition_before_commit", state.step)
        with self._atomic():
            # The WHERE clause is optimistic concurrency: if another worker
            # advanced this run, our write fails rather than clobbering it.
            # It goes first here so that a stale worker is refused by the
            # fence, with a clear error, before it touches the event table.
            n = self.db.execute(
                "UPDATE runs SET status=?, machine=?, seq=?, resume_at=?, "
                "       resume_key=?, updated_at=? "
                "WHERE run_id=? AND seq=? AND worker_id=?",
                (*_row_fields(state), now(), state.run_id, expected_seq,
                 lease.worker_id)).rowcount
            if n != 1:
                raise ConcurrentModification(state.run_id, expected_seq=expected_seq)
            if state.status is not RunStatus.RUNNING:   # nobody holds a run that is not running
                self.db.execute("UPDATE runs SET worker_id=NULL WHERE run_id=?", (state.run_id,))
            checkpoint_hook("mid_commit", state.step)   # raises inside: rolled back
            for run_id, e in tx.events:
                self._insert_events(run_id, [e])
            for rec in tx.effects:
                self._upsert_effect(rec)
        checkpoint_hook("after_commit_before_lease_renew", state.step)

    def put_snapshot(self, state: RunState) -> None:
        raw = {f.name: getattr(state, f.name) for f in dataclasses.fields(RunState)
               if f.name != "effects"}
        raw["effects"] = []
        raw["snapshot_seq"] = state.seq
        text = json.dumps({k: encode(v) for k, v in raw.items()}, separators=(",", ":"))
        with self._atomic():
            self.db.execute("INSERT OR REPLACE INTO run_snapshots (run_id, seq, state) "
                            "VALUES (?,?,?)", (state.run_id, state.seq, text))
            self.db.execute("UPDATE runs SET snapshot_seq=? WHERE run_id=?",
                            (state.seq, state.run_id))
        self.written["snapshots"] += len(text)
        state.snapshot_seq = state.seq

    def drop_snapshots(self, run_id: str | None = None) -> None:
        """Rule 3 of 39.6: snapshots are disposable."""
        self.db.execute("DELETE FROM run_snapshots WHERE (? IS NULL OR run_id=?)",
                        (run_id, run_id))

    def park(self, state: RunState, lease: Lease) -> None:
        """Persist a suspension decided outside a transition (reconciliation
        found an effect nothing can settle). What the run has spent goes
        with it: a run can be parked for an answer it paid for and could
        not use (44.4), and that charge has no transition to ride on."""
        e = Event("parked", now(), {"set": {"status": state.status, "resume": state.resume,
                                            "suspended_at": now(),
                                            "budget_spent": state.budget_spent}}, state.seq + 1)
        with self._atomic():
            self._insert_events(state.run_id, [e])
            self.db.execute(
                "UPDATE runs SET status=?, seq=?, resume_at=NULL, resume_key=?, updated_at=?, "
                " worker_id=NULL WHERE run_id=? AND worker_id=?",      # parked: nobody holds it
                (state.status.value, e.seq, state.resume.key if state.resume else None,
                 now(), state.run_id, lease.worker_id))
        state.seq, state.suspended_at = e.seq, e.payload["set"]["suspended_at"]

    def fact_changed(self, state: RunState, lease: Lease, note: str) -> None:
        """What resumption found had moved while the run was paused (39.4):
        the pinned facts as they are now, and the note the model is shown.
        An event like any other, fenced like any other, so that the next
        resume rebuilds the same history and does not tell the model twice
        or, after a crash, not at all."""
        e = Event("fact_changed", now(), {"note": note, "set": {"pinned": state.pinned}},
                  state.seq + 1)
        with self._atomic():
            n = self.db.execute(
                "UPDATE runs SET seq=?, updated_at=? WHERE run_id=? AND seq=? AND worker_id=?",
                (e.seq, now(), state.run_id, state.seq, lease.worker_id)).rowcount
            if n != 1:
                raise ConcurrentModification(state.run_id, expected_seq=state.seq)
            self._insert_events(state.run_id, [e])
        state.seq = e.seq

    def settle_effect(self, run_id: str, idempotency_key: str, status: str) -> None:
        """A person decided what an unresolvable effect did."""
        assert status in ("ok", "failed")
        self.db.execute("UPDATE run_effects SET status=?, finished_at=? "
                        "WHERE run_id=? AND idempotency_key=? AND status='intent'",
                        (status, now(), run_id, idempotency_key))

    # -- internals -----------------------------------------------------------------
    @contextmanager
    def _atomic(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:       # a simulated crash too: nothing half-applied
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def _insert_events(self, run_id: str, events: list[Event]) -> None:
        size = 0
        for e in events:
            payload = dumps(e.payload)
            self.db.execute("INSERT INTO run_events (run_id, seq, kind, payload, at) "
                            "VALUES (?,?,?,?,?)", (run_id, e.seq, e.kind, payload, e.at))
            size += len(payload) + len(e.kind) + 24
        self.written["events"] += size
        # Section 42.7: durable bytes are a per-tenant quantity, counted
        # where they are written.
        self.db.execute(
            "INSERT INTO tenant_usage (tenant_id, state_bytes) "
            "SELECT tenant_id, ? FROM runs WHERE run_id=? "
            "ON CONFLICT (tenant_id) DO UPDATE SET state_bytes = state_bytes + excluded.state_bytes",
            (size, run_id))

    def _upsert_effect(self, rec: EffectRecord) -> None:
        # ON CONFLICT DO UPDATE, not DO NOTHING: an intent being promoted to
        # an outcome is a legitimate second write under the same key.
        self.db.execute(
            "INSERT INTO run_effects (run_id, idempotency_key, step, tool, "
            "  effect_class, status, fingerprint, at, finished_at, result_sha256) "
            "VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (run_id, idempotency_key) DO UPDATE "
            "  SET status = excluded.status, "
            "      finished_at = excluded.finished_at, "
            "      result_sha256 = excluded.result_sha256 "
            "  WHERE run_effects.status <> 'ok'",       # never reopen a completed effect
            rec.as_row())
        self.written["effects"] += 160
