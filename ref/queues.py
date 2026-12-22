"""queues.py: ten thousand runs instead of one. Chapter 42.

Everything here is allocation. The store (store.py) already has the claim,
the lease and the fence; this file decides who may claim what, what a run
may spend of a quota that belongs to somebody else, what happens to a run
the runtime cannot process, and whether a new run is accepted at all.

The book prints concurrency_cap, DeadLetter, DEGRADATION_LADDER,
TokenBucket, on_rate_limited, worker_loop and admit.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

import durable
from durable import (Cancelled, ConcurrentModification, Lease, LeaseLost, Resume, RunState,
                     RunStatus, UnmigratableRun, load, now, resume)
from machine import S
from scheduler import Claim, Scheduler

QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    tenant_id           TEXT PRIMARY KEY,
    plan_max_concurrent INTEGER NOT NULL DEFAULT 8,
    reserved            INTEGER NOT NULL DEFAULT 0,
    max_state_bytes     INTEGER
);

CREATE TABLE IF NOT EXISTS timers (
    timer_id    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    fire_at     REAL NOT NULL,
    kind        TEXT NOT NULL,    -- deadline|poll|reminder|escalation
    payload     TEXT,
    fired       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS timers_due ON timers (fire_at) WHERE NOT fired;

CREATE TABLE IF NOT EXISTS dead_letters (
    run_id             TEXT PRIMARY KEY,
    reason             TEXT NOT NULL,
    detail             TEXT NOT NULL,
    state_snapshot_uri TEXT NOT NULL,
    attempts           INTEGER NOT NULL,
    replayable         INTEGER NOT NULL,
    from_class         TEXT NOT NULL,
    at                 REAL NOT NULL
);
"""


def ensure_schema(store) -> None:
    if not getattr(store, "_queue_schema", False):
        store.db.executescript(QUEUE_SCHEMA)
        store._queue_schema = True


class Class(str, Enum):
    INTERACTIVE = "interactive"
    BATCH = "batch"
    RETRY = "retry"
    DLQ = "dlq"             # no worker serves it; a person does (42.3.3)


# ---------------------------------------------------------------------------
# 42.3.2: fairness across tenants
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    plan_max_concurrent: int = 8
    reserved: int = 0
    max_state_bytes: int | None = None


def concurrency_cap(tenant: Tenant, pool_size: int, active_tenants: int) -> int:
    """A floor that guarantees progress, and that widens as other tenants go quiet."""
    floor = max(1, pool_size // max(active_tenants, 1))
    return min(tenant.plan_max_concurrent, max(floor, tenant.reserved))


class Tenants:
    def __init__(self, store, pool_size: int):
        self.store, self.pool_size = store, pool_size
        ensure_schema(store)

    def put(self, tenant: Tenant) -> None:
        self.store.db.execute(
            "INSERT OR REPLACE INTO tenants (tenant_id, plan_max_concurrent, reserved, "
            " max_state_bytes) VALUES (?,?,?,?)",
            (tenant.tenant_id, tenant.plan_max_concurrent, tenant.reserved,
             tenant.max_state_bytes))

    def get(self, tenant_id: str) -> Tenant:
        row = self.store.db.execute(
            "SELECT tenant_id, plan_max_concurrent, reserved, max_state_bytes FROM tenants "
            "WHERE tenant_id=?", (tenant_id,)).fetchone()
        return Tenant(*row) if row else Tenant(tenant_id)

    def at_cap(self) -> set[str]:
        """Tenants that may not be given another worker right now. Called
        inside the claim's transaction, so the count it reads is the count
        the claim acts on."""
        t = now()
        db = self.store.db
        active = [r[0] for r in db.execute(
            "SELECT DISTINCT tenant_id FROM runs "
            "WHERE status IN ('created', 'running', 'suspended')")]
        holding = dict(db.execute(
            "SELECT tenant_id, COUNT(*) FROM runs WHERE status='running' "
            "AND lease_expires >= ? GROUP BY tenant_id", (t,)))
        return {tid for tid in active
                if holding.get(tid, 0) >= concurrency_cap(self.get(tid), self.pool_size,
                                                          len(active))}

    def state_bytes(self, tenant_id: str) -> int:
        row = self.store.db.execute("SELECT state_bytes FROM tenant_usage WHERE tenant_id=?",
                                    (tenant_id,)).fetchone()
        return row[0] if row else 0

    def state_bytes_exceeded(self, tenant_id: str) -> bool:
        limit = self.get(tenant_id).max_state_bytes
        return limit is not None and self.state_bytes(tenant_id) >= limit


# ---------------------------------------------------------------------------
# 42.3.3: the dead-letter queue
# ---------------------------------------------------------------------------

class DLQReason(str, Enum):
    UNPARSEABLE = "unparseable"     # its state will not load
    POISON = "poison"               # it has taken down the workers that claimed it
    RUNTIME_ERROR = "runtime_error"  # the runtime raised while processing it


@dataclass
class DeadLetter:
    run_id: str
    reason: DLQReason        # UNPARSEABLE | POISON | RUNTIME_ERROR
    detail: str              # human-readable, first thing anyone reads
    state_snapshot_uri: str  # the exact state that broke it
    attempts: int
    replayable: bool         # can this be re-enqueued after a code fix?


def dead_letter(store, run_id: str, reason: DLQReason, detail: str,
                replayable: bool = True) -> DeadLetter:
    """Take a run the RUNTIME could not process out of every worker's
    reach, with the state that broke it. Not for a run that failed its
    task: that is an ordinary terminal state the user should see."""
    ensure_schema(store)
    row = store.row(run_id)
    raw_state, _ = store.db.execute(
        "SELECT state, seq FROM run_snapshots WHERE run_id=? ORDER BY seq DESC LIMIT 1",
        (run_id,)).fetchone() or (None, 0)
    tail = store.db.execute("SELECT seq, kind, payload FROM run_events WHERE run_id=? "
                            "ORDER BY seq DESC LIMIT 20", (run_id,)).fetchall()
    sha = store.blobs.put(json.dumps({"row": row, "snapshot": raw_state, "last_events": tail},
                                     default=str))
    letter = DeadLetter(run_id, reason, detail, f"blob:{sha}", row["reclaims"] + 1, replayable)
    t = now()
    with store._atomic():
        store.db.execute(
            "INSERT OR REPLACE INTO dead_letters (run_id, reason, detail, state_snapshot_uri, "
            " attempts, replayable, from_class, at) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, reason.value, detail, letter.state_snapshot_uri, letter.attempts,
             int(replayable), row["class"] if row["class"] != Class.DLQ.value else "batch", t))
        store.db.execute(
            "UPDATE runs SET class=?, status='suspended', resume_at=NULL, resume_key=NULL, "
            " worker_id=NULL, seq=seq+1, updated_at=? WHERE run_id=?",
            (Class.DLQ.value, t, run_id))
        store._insert_events(run_id, [durable.Event("dead_lettered", t, {
            "set": {"status": RunStatus.SUSPENDED,
                    "resume": Resume.human(reason=f"dead letter: {reason.value}: {detail}")},
            "reason": reason.value}, row["seq"] + 1)])
    return letter


def dead_letters(store) -> list[DeadLetter]:
    ensure_schema(store)
    return [DeadLetter(r[0], DLQReason(r[1]), r[2], r[3], r[4], bool(r[5]))
            for r in store.db.execute(
                "SELECT run_id, reason, detail, state_snapshot_uri, attempts, replayable "
                "FROM dead_letters ORDER BY at")]


def replay(store, run_id: str) -> bool:
    """After the fix is deployed: back to its class, claimable, and with
    its reclaim count cleared, or the poison check would send it straight
    back here."""
    ensure_schema(store)
    row = store.db.execute("SELECT replayable, from_class FROM dead_letters WHERE run_id=?",
                           (run_id,)).fetchone()
    if row is None or not row[0]:
        return False
    with store._atomic():
        store.db.execute("UPDATE runs SET class=?, resume_at=?, reclaims=0 "
                         "WHERE run_id=? AND class=?", (row[1], now(), run_id, Class.DLQ.value))
        store.db.execute("DELETE FROM dead_letters WHERE run_id=?", (run_id,))
    return True


def fail_or_dlq(store, run_id: str, exc: BaseException) -> DeadLetter | None:
    """The worker loop's last resort. Whatever raised, it was the runtime
    and not the task: a task's failure is a transition, not an exception."""
    from reliability import CorruptState, Unrecoverable, recover
    if isinstance(exc, (UnmigratableRun, json.JSONDecodeError, KeyError, TypeError, CorruptState)):
        # The state would not load, or loaded as something impossible. The
        # log may still be whole (43.6): try that before giving up.
        try:
            recover(run_id, store)
            return None
        except Unrecoverable as why:
            return dead_letter(store, run_id, DLQReason.UNPARSEABLE,
                               f"{type(exc).__name__}: {exc}; and {why}")
    return dead_letter(store, run_id, DLQReason.RUNTIME_ERROR, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 42.5: a quota denominated in tokens
# ---------------------------------------------------------------------------

class TokenBucket:
    """Tokens per minute, reserved on estimate and reconciled on completion."""

    def __init__(self, capacity: int, refill_per_s: float, clock=time.monotonic):
        self.capacity, self.refill, self.clock = capacity, refill_per_s, clock
        self.available = float(capacity)
        self.reserved: dict[str, int] = {}
        self.last = clock()

    def _refill(self) -> None:
        now = self.clock()
        self.available = min(self.capacity,
                             self.available + (now - self.last) * self.refill)
        self.last = now

    def reserve(self, call_id: str, estimate: int) -> bool:
        self._refill()
        estimate = min(estimate, self.capacity)    # or a large call would wait forever
        if self.available < estimate:
            return False                       # the caller degrades or waits
        self.available -= estimate
        self.reserved[call_id] = estimate
        return True

    def settle(self, call_id: str, actual: int) -> None:
        estimate = self.reserved.pop(call_id, 0)
        # Give back an over-estimate; charge an under-estimate against the future.
        self.available = min(self.capacity, self.available + (estimate - actual))

    # --- not printed ---------------------------------------------------------
    def wait_s(self, estimate: int) -> float:
        """How long until a reservation of this size could succeed."""
        self._refill()
        short = min(estimate, self.capacity) - self.available
        return max(0.0, short / self.refill) if self.refill > 0 else float("inf")

    def on_rate_limited(self, retry_after: float | None) -> float:
        return on_rate_limited(retry_after, self)


def on_rate_limited(retry_after: float | None, bucket: TokenBucket) -> float:
    bucket._refill()
    bucket.available = min(bucket.available, 0.0)   # trust the provider, not us
    return 5.0 if retry_after is None else float(retry_after)   # no jitter


class TenantQuota:
    """One provider quota, shared (42.5.3). Each tenant has a bucket sized
    at its floor that nobody else can drain; what is left over is one
    shared bucket that anyone may borrow from. A reservation tries the
    tenant's own bucket first."""

    def __init__(self, tokens_per_minute: int, tenants: list[str], floor_share: float = 0.5,
                 clock=time.monotonic):
        n = max(len(tenants), 1)
        floor = int(tokens_per_minute * floor_share / n)
        self.own = {t: TokenBucket(floor, floor / 60.0, clock) for t in tenants}
        rest = tokens_per_minute - floor * len(tenants)
        self.shared = TokenBucket(rest, rest / 60.0, clock)
        self.where: dict[str, TokenBucket] = {}
        self.attempts = self.refusals = 0

    def reserve(self, tenant: str, call_id: str, estimate: int) -> bool:
        self.attempts += 1
        for bucket in (self.own.get(tenant), self.shared):
            if bucket is not None and bucket.reserve(call_id, estimate):
                self.where[call_id] = bucket
                return True
        self.refusals += 1
        return False

    def settle(self, call_id: str, actual: int) -> None:
        bucket = self.where.pop(call_id, None)
        if bucket is not None:
            bucket.settle(call_id, actual)

    def wait_s(self, tenant: str, estimate: int) -> float:
        own = self.own.get(tenant)
        return min(b.wait_s(estimate) for b in (own, self.shared) if b is not None)

    def refusal_rate(self) -> float:
        return self.refusals / self.attempts if self.attempts else 0.0

    def on_rate_limited(self, tenant: str) -> None:
        """A 429 means our accounting is behind the provider's. Empty the
        buckets this tenant draws on; they refill at the usual rate."""
        for bucket in (self.own.get(tenant), self.shared):
            if bucket is not None:
                on_rate_limited(None, bucket)


class OutputEstimator:
    """How many output tokens to reserve for a call that has not happened.
    A rolling 80th percentile of what calls of this kind actually produced,
    keyed by model and by whether the request allows extended reasoning;
    until there is history, the cap the request carries."""

    def __init__(self, window: int = 200, quantile: float = 0.8):
        self.window, self.quantile = window, quantile
        self.seen: dict[tuple, deque] = {}

    def estimate(self, model: str, reasoning: bool, max_tokens: int) -> int:
        history = self.seen.get((model, reasoning))
        if not history or len(history) < 20:
            return max_tokens
        ordered = sorted(history)
        return min(max_tokens, ordered[min(len(ordered) - 1,
                                           int(self.quantile * len(ordered)))])

    def observe(self, model: str, reasoning: bool, output_tokens: int) -> None:
        self.seen.setdefault((model, reasoning), deque(maxlen=self.window)).append(output_tokens)


class RunLimiter:
    """What the worker loop asks before a model turn (42.8): can this run
    afford it? Reserves the context it is about to send plus an estimate
    of the reply, and settles with what the turn really used."""

    def __init__(self, quota: TenantQuota, store, estimator: OutputEstimator | None = None,
                 model: str = "default", max_output: int = 4_000):
        self.quota, self.store = quota, store
        self.estimator = estimator or OutputEstimator()
        self.model, self.max_output = model, max_output
        self.open: dict[str, tuple[str, int, int]] = {}     # run -> (call id, tokens before, est)

    def _tenant(self, run_id: str) -> str:
        return self.store.row(run_id)["tenant_id"]

    def reserve_for(self, ctx) -> bool:
        rs = ctx.state
        if rs.machine is not S.AWAITING_MODEL:
            return True                         # only a model turn spends the quota
        prompt = sum(len(m.content or "") for m in ctx.messages) // 4
        estimate = prompt + self.estimator.estimate(self.model, False, self.max_output)
        call_id = f"{rs.run_id}:{rs.seq}"
        if not self.quota.reserve(self._tenant(rs.run_id), call_id, estimate):
            return False
        spent = rs.budget_spent.input_tokens + rs.budget_spent.output_tokens
        self.open[rs.run_id] = (call_id, spent, estimate)
        return True

    def settle_for(self, ctx) -> None:
        """Also on the failure path: a reservation that is never settled is
        capacity nobody can use (42.5.1)."""
        held = self.open.pop(ctx.state.run_id, None)
        if held is None:
            return
        call_id, before, _ = held
        b = ctx.state.budget_spent
        used = b.input_tokens + b.output_tokens - before
        self.quota.settle(call_id, used)
        if used:
            self.estimator.observe(self.model, False, self._last_output(ctx))
        if ctx.state.machine is S.BACKING_OFF:      # the provider said 429 (42.5.2):
            self.quota.on_rate_limited(self._tenant(ctx.state.run_id))  # it knows better

    @staticmethod
    def _last_output(ctx) -> int:
        last = next((m for m in reversed(ctx.messages) if m.role == "assistant"), None)
        return len((last.content or "")) // 4 if last else 0

    def retry_in(self, ctx) -> float:
        prompt = sum(len(m.content or "") for m in ctx.messages) // 4
        return self.quota.wait_s(self._tenant(ctx.state.run_id),
                                 prompt + self.estimator.estimate(self.model, False,
                                                                  self.max_output))


class NoLimit:
    def reserve_for(self, ctx) -> bool: return True
    def settle_for(self, ctx) -> None: pass
    def retry_in(self, ctx) -> float: return 0.0


# ---------------------------------------------------------------------------
# 42.6: sleeping
# ---------------------------------------------------------------------------

class Timers:
    """Timers are rows. The contract is: never early, and at least once."""

    def __init__(self, store):
        self.store = store
        ensure_schema(store)

    def set(self, timer_id: str, run_id: str, fire_at: float, kind: str,
            payload: dict | None = None) -> None:
        self.store.db.execute(
            "INSERT OR IGNORE INTO timers (timer_id, run_id, fire_at, kind, payload) "
            "VALUES (?,?,?,?,?)", (timer_id, run_id, fire_at, kind, json.dumps(payload or {})))

    def sweep(self, limit: int = 500, spread_s: float = 0.0) -> list[tuple[str, str, dict]]:
        """Fire what is due, oldest first, at most `limit` at a time. The
        only clock consulted is the store's. Waking the run and marking the
        timer fired are one transaction, so a timer is never marked fired
        for a run that was not woken. `spread_s` staggers the wake-ups of
        a backlog, so that an outage's worth of overdue timers does not
        become one second's worth of claims."""
        t = now()
        fired = []
        with self.store._atomic():
            due = self.store.db.execute(
                "SELECT timer_id, run_id, kind, payload FROM timers "
                "WHERE NOT fired AND fire_at <= ? ORDER BY fire_at LIMIT ?", (t, limit)).fetchall()
            for i, (timer_id, run_id, kind, payload) in enumerate(due):
                at = t + (spread_s * i / len(due) if spread_s else 0.0)
                details = json.loads(payload or "{}")
                self.wake(run_id, kind, at, details)
                self.store.db.execute("UPDATE timers SET fired=1 WHERE timer_id=?", (timer_id,))
                fired.append((run_id, kind, details))
        return fired

    def wake(self, run_id: str, kind: str, at: float, details: dict | None = None) -> None:
        """Idempotent: doing it twice leaves what doing it once left. A
        deadline asks the run to stop; anything else makes it claimable.
        A deadline may be conditional (43.8): `if_seq` names the event the
        run was at when the deadline was set, and a run that has moved on
        since is left alone."""
        details = details or {}
        if kind == "deadline":
            if_seq = details.get("if_seq")
            self.store.db.execute(
                "UPDATE runs SET cancel_requested_at=?, cancel_reason=?, "
                " resume_at=COALESCE(resume_at, ?) "
                "WHERE run_id=? AND cancel_requested_at IS NULL "
                "AND status IN ('created', 'running', 'suspended') "
                "AND (? IS NULL OR seq = ?)",
                (at, details.get("reason", "deadline reached"), at, run_id, if_seq, if_seq))
        else:
            self.store.db.execute(
                "UPDATE runs SET resume_at=? WHERE run_id=? AND status='suspended' "
                "AND (resume_at IS NULL OR resume_at > ?)", (at, run_id, at))


# ---------------------------------------------------------------------------
# 42.4: backpressure
# ---------------------------------------------------------------------------

class SystemHealth:
    """The four signals of section 42.4.1, read from the store and from
    what the workers report."""

    def __init__(self, store, quota: TenantQuota | None = None, window: int = 500):
        self.store, self.quota = store, quota
        self.claim_latencies: deque = deque(maxlen=window)
        self.claims = self.reclaims = 0
        self.finished: deque = deque(maxlen=window)        # completion times

    def oldest_runnable_age(self, cls: Class) -> float:
        """Age of the head of the queue, in seconds. Not depth: a deep queue
        that is draining has a young head, and a short one that is stuck
        has an old one."""
        t = now()
        row = self.store.db.execute(
            "SELECT MIN(CASE WHEN status='created' THEN COALESCE(resume_at, created_at) "
            "                ELSE resume_at END) FROM runs "
            "WHERE class=? AND ((status='created' AND (resume_at IS NULL OR resume_at <= ?)) "
            "  OR (status='suspended' AND resume_at IS NOT NULL AND resume_at <= ?))",
            (cls.value, t, t)).fetchone()
        return 0.0 if row[0] is None else max(0.0, t - row[0])

    def runnable(self, cls: Class) -> int:
        t = now()
        return self.store.db.execute(
            "SELECT COUNT(*) FROM runs WHERE class=? AND ((status='created' "
            " AND (resume_at IS NULL OR resume_at <= ?)) OR (status='suspended' "
            " AND resume_at IS NOT NULL AND resume_at <= ?))", (cls.value, t, t)).fetchone()[0]

    def note_claim(self, waited_s: float, reclaimed: bool) -> None:
        self.claim_latencies.append(waited_s)
        self.claims += 1
        self.reclaims += reclaimed

    def note_finished(self) -> None:
        self.finished.append(now())

    def claim_latency_p95(self) -> float:
        xs = sorted(self.claim_latencies)
        return xs[int(0.95 * (len(xs) - 1))] if xs else 0.0

    def reclaim_rate(self) -> float:
        return self.reclaims / self.claims if self.claims else 0.0

    def refusal_rate(self) -> float:
        return self.quota.refusal_rate() if self.quota else 0.0

    def drain_rate(self, over_s: float = 300.0) -> float:
        """Runs finished per second, lately."""
        t = now()
        recent = [x for x in self.finished if x >= t - over_s]
        return len(recent) / over_s


def stuck(store, for_s: float) -> list[str]:
    """Runs whose lease is alive and whose step counter is not: held by a
    worker that is heartbeating, with no transition committed for `for_s`
    seconds. A heartbeat says the worker exists. This says whether the run
    is going anywhere (42.2)."""
    t = now()
    return [r[0] for r in store.db.execute(
        "SELECT run_id FROM runs WHERE status='running' AND lease_expires >= ? "
        "AND updated_at < ? ORDER BY updated_at", (t, t - for_s))]


DEGRADATION_LADDER = [
    ("branch_width", 4, 1),          # section 41.8: near-free, it was worth 5%
    ("consistency_samples", 5, 1),   # section 36.4: cuts cost ~5x
    ("model", "large", "medium"),    # the one users can feel
    ("max_steps", 40, 20),           # last resort: truncates hard tasks
]


def ladder_for(health: SystemHealth) -> list[tuple]:
    """How far down the ladder to go, from how often the quota is refusing:
    one rung at 5% (the alert threshold of 42.4.1), another at each doubling."""
    rate, rungs, at = health.refusal_rate(), 0, 0.05
    while rate >= at and rungs < len(DEGRADATION_LADDER):
        rungs, at = rungs + 1, at * 2
    return DEGRADATION_LADDER[:max(rungs, 1)]


def degrade(config: dict, rungs: list[tuple]) -> dict:
    """A run's configuration with the given rungs applied. A rung only ever
    lowers a setting; it never raises one the caller had already set lower."""
    out = dict(config)
    for name, normal, reduced in rungs:
        if out.get(name, normal) == normal:
            out[name] = reduced
    return out


@dataclass(frozen=True)
class RunRequest:
    tenant: str
    goal: str
    interactive: bool = False
    principal: str = "user"
    priority: int = 0


@dataclass(frozen=True)
class Admission:
    accepted: bool
    cls: Class | None = None
    degrade: tuple = ()
    not_before: float | None = None
    reason: str = ""
    retry_after: float | None = None

    @classmethod
    def accept(cls, klass: Class, degrade=(), not_before: float | None = None) -> "Admission":
        return cls(True, klass, tuple(degrade), not_before)

    @classmethod
    def reject(cls, reason: str, retry_after: float | None) -> "Admission":
        return cls(False, reason=reason, retry_after=retry_after)


@dataclass
class AdmissionConfig:
    latency_target: dict = field(default_factory=lambda: {Class.INTERACTIVE: 5.0,
                                                          Class.BATCH: 300.0})
    defer_s: float = 3600.0


@dataclass
class AdmissionDeps:
    store: Any
    quota: Tenants                      # per-tenant quotas, of which bytes are one
    cfg: AdmissionConfig = field(default_factory=AdmissionConfig)


def classify(req: RunRequest) -> Class:
    return Class.INTERACTIVE if req.interactive else Class.BATCH


def next_quiet_window(deps) -> float:
    """When deferred work may start: now plus the configured delay. A
    deployment with a real traffic curve puts its nightly trough here."""
    return now() + deps.cfg.defer_s


def estimate_drain(health: SystemHealth, cls: Class) -> float:
    """Seconds until the queue ahead would be gone at the recent rate."""
    rate = health.drain_rate()
    return 60.0 if rate <= 0 else min(3600.0, health.runnable(cls) / rate)


def admit(req: RunRequest, health: SystemHealth, deps) -> Admission:
    """Called once, synchronously, before a run exists. Everything it
    decides is recorded on the run, so the trace explains the behaviour."""
    cls = classify(req)                                  # section 42.3.1
    if deps.quota.state_bytes_exceeded(req.tenant):
        return Admission.reject("storage quota exceeded", retry_after=None)

    age = health.oldest_runnable_age(cls)
    target = deps.cfg.latency_target[cls]

    if age < target:
        return Admission.accept(cls)
    if age < 2 * target and cls is Class.INTERACTIVE:
        return Admission.accept(cls, degrade=ladder_for(health))   # 42.4.2
    if cls is Class.BATCH:
        return Admission.accept(cls, not_before=next_quiet_window(deps))
    return Admission.reject("system at capacity",
                            retry_after=estimate_drain(health, cls))


def submit(req: RunRequest, run_id: str, health: SystemHealth, deps) -> Admission:
    """Admission, and then the run, with what admission decided written on
    it: a degraded or deferred run says so in its own log."""
    decision = admit(req, health, deps)
    if not decision.accepted:
        return decision
    store = deps.store
    store.create(RunState.new(run_id, goal=req.goal, principal=req.principal),
                 priority=req.priority, tenant=req.tenant, cls=decision.cls.value,
                 not_before=decision.not_before)
    if decision.degrade or decision.not_before:
        with store._atomic():
            store.db.execute("UPDATE runs SET seq=2 WHERE run_id=?", (run_id,))
            store._insert_events(run_id, [durable.Event("admitted", now(), {
                "class": decision.cls.value, "degrade": [list(r) for r in decision.degrade],
                "not_before": decision.not_before}, 2)])
    return decision


# ---------------------------------------------------------------------------
# 42.2 and 42.8: the worker
# ---------------------------------------------------------------------------

class Heartbeat:
    """Renews a lease on a timer while a transition runs, so that a slow
    model call does not cost the worker its run (42.2.1). It says the
    worker is alive. It does not say the run is making progress: that is
    the step counter's job."""

    def __init__(self, store, run_id: str, worker_id: str, lease_s: float):
        self.store, self.run_id, self.worker_id, self.lease_s = store, run_id, worker_id, lease_s
        self.lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def _beat(self) -> None:
        while not self._stop.wait(self.lease_s / 3):
            try:
                self.store.renew(Lease(self.run_id, self.worker_id, 0.0), ttl_s=self.lease_s)
            except LeaseLost:
                self.lost = True
                return

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=self.lease_s)


@dataclass
class WorkerConfig:
    worker_id: str
    classes: tuple[str, ...] = (Class.INTERACTIVE.value, Class.BATCH.value, Class.RETRY.value)
    lease_s: float = 60.0
    idle_poll_s: float = 0.5
    max_reclaims: int = 4               # after this, a run is poison (42.2.1)


@dataclass
class Metrics:
    counts: dict[str, int] = field(default_factory=dict)

    def inc(self, name: str) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1


@dataclass
class WorkerDeps:
    store: Any
    agent: Any                          # durable.Deps: kernel, tools, policy, gateway
    scheduler: Scheduler
    tenants: Tenants
    limiter: Any = field(default_factory=NoLimit)
    health: SystemHealth | None = None
    metrics: Metrics = field(default_factory=Metrics)
    shutdown: threading.Event = field(default_factory=threading.Event)


def worker_loop(cfg: WorkerConfig, deps: WorkerDeps) -> None:
    store = deps.store
    while not deps.shutdown.is_set():
        run_id = store.claim_next(cfg.worker_id, cfg.lease_s, classes=cfg.classes,
                                  at_cap=deps.tenants.at_cap)       # 42.2, 42.3
        if run_id is None:
            deps.shutdown.wait(cfg.idle_poll_s)                     # not a busy loop
            continue
        try:
            if store.row(run_id)["reclaims"] >= cfg.max_reclaims:   # 42.2.1
                dead_letter(store, run_id, DLQReason.POISON,
                            f"reclaimed {cfg.max_reclaims} times")
                continue
            with Heartbeat(store, run_id, cfg.worker_id, cfg.lease_s):
                run_claimed(run_id, cfg, deps)
        except (LeaseLost, ConcurrentModification):
            deps.metrics.inc("lease_lost")                  # another worker owns it
        except Cancelled as stop:                           # section 41.4.2
            store.cancel_run(load(store, run_id), Lease(run_id, cfg.worker_id, 0.0), str(stop))
        except Exception as e:
            fail_or_dlq(store, run_id, e)                   # section 42.3.3
        finally:
            store.release_lease(run_id, cfg.worker_id)      # never hold on exit


def run_claimed(run_id: str, cfg: WorkerConfig, deps: WorkerDeps) -> None:
    """One claim. Step the run until it stops by itself, is told to stop,
    cannot afford its next turn, or should give its worker to someone else."""
    store, kernel = deps.store, deps.agent.kernel
    ctx = resume(store, run_id, cfg.worker_id, deps.agent)          # section 39.4
    if ctx.state.status is RunStatus.SUSPENDED:                     # reconciliation parked it
        store.park(ctx.state, ctx.lease)
        return
    row = store.row(run_id)
    claim = Claim(run_id, priority=row["priority"])
    while ctx.state.status is RunStatus.RUNNING and not deps.shutdown.is_set():
        if reason := store.cancel_requested(run_id):
            raise Cancelled(reason)
        if deps.tenants.state_bytes_exceeded(row["tenant_id"]):     # section 42.7
            ctx.state.status = RunStatus.SUSPENDED                  # suspended, not killed
            ctx.state.resume = Resume.human(reason="tenant storage quota exceeded")
            store.park(ctx.state, ctx.lease)
            return
        if not deps.limiter.reserve_for(ctx):                       # section 42.5
            store.yield_run(run_id, cfg.worker_id, not_before=deps.limiter.retry_in(ctx))
            return
        try:
            ctx = kernel.advance(ctx)                               # one transition
        finally:
            deps.limiter.settle_for(ctx)                            # on the failure path too
        kernel.after_commit(ctx)
        claim.steps += 1
        if ctx.state.status is RunStatus.RUNNING and deps.scheduler.should_yield(claim):
            store.yield_run(run_id, cfg.worker_id)                  # section 40.4
            return
    if deps.health is not None and ctx.state.status is not RunStatus.RUNNING:
        deps.health.note_finished()
