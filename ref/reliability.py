"""reliability.py: Chapter 43. Agents as unreliable distributed systems.

What is printed in the book and held identical here by tests/test_listings.py:
with_retry (24.2.2), RetryBudget (43.3.2), hedged (43.3.3), available_tools
(43.4.1), default_caps (43.4.2), BudgetStack (43.5), check_invariants and
recover (43.6), DegradationController (43.7.1), out_of_ideas (43.8) and
wasted_spend (43.9).

The shape, in one paragraph. Nothing in Chapters 39 to 42 is edited. The
reliability layer goes AROUND what they built, at the three places where a
run touches something that can fail: the tool plane (GuardedPlane: breaker,
bulkhead, the one retry loop), the model gateway (ReliableGateway: a failing
provider is waited for, never hammered) and the step boundary
(ReliableKernel: invariants, the budget, the mode). `reliable(deps, rel)`
returns Chapter 39's Deps with the three wrapped, and Chapter 42's worker
runs it unchanged.
"""
from __future__ import annotations

import asyncio
import enum
import json
import math
import random
import threading
import time
import urllib.error
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

import durable
from agent import call_fingerprint, tool_error
from durable import (Effect, EffectRecord, Event, RateLimited, Resume, RunState, RunStatus, Spend,
                     ToolPlane, apply_event)
from machine import S, TERMINAL
from model import MalformedToolCall, Message, ToolCall
from tools import Tool, ToolRegistry, Transient

FINISHED = (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.REAPED)


def _now() -> float:
    return durable.now()


# ---------------------------------------------------------------------------
# 24.2.2: backoff and jitter for one call (the loop 43.3.1 says to have once)
# ---------------------------------------------------------------------------

class DeadlineExceeded(Exception):
    pass


def with_retry(fn, *, attempts: int = 3, base: float = 0.25,
               cap: float = 8.0, deadline: float) -> Any:
    last = None
    for i in range(attempts):
        if time.monotonic() >= deadline:
            raise DeadlineExceeded(last)
        try:
            return fn()
        except Transient as exc:
            last = exc
            if i == attempts - 1:
                raise
            # Respect the server first; it knows more than the formula does.
            wait = exc.retry_after or random.uniform(0, min(cap, base * 2 ** i))
            time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
    raise last


# ---------------------------------------------------------------------------
# 43.3.2: a budget on retries, as a fraction of traffic
# ---------------------------------------------------------------------------

class RollingCount:
    """A count over the last `window_s` seconds, kept in one-second buckets."""

    def __init__(self, window_s: float, clock: Callable[[], float] | None = None):
        self.window, self.clock = window_s, clock or _now
        self.buckets: deque[list] = deque()         # [second, count], oldest first
        self.lock = threading.Lock()

    def _trim(self, t: float) -> None:
        while self.buckets and self.buckets[0][0] <= t - self.window:
            self.buckets.popleft()

    def inc(self, n: int = 1) -> None:
        t = self.clock()
        with self.lock:
            self._trim(t)
            if self.buckets and self.buckets[-1][0] == int(t):
                self.buckets[-1][1] += n
            else:
                self.buckets.append([int(t), n])

    def value(self) -> int:
        with self.lock:
            self._trim(self.clock())
            return sum(b[1] for b in self.buckets)


class RetryBudget:
    """Retries in the window may not exceed `ratio` of the successes in
    it. The floor lets a quiet system retry at all; past it, a dependency
    that has stopped answering stops being asked."""

    def __init__(self, ratio: float = 0.10, window_s: float = 60.0, floor: int = 10,
                 clock=None):
        self.ratio, self.floor = ratio, floor
        self.successes, self.retries = RollingCount(window_s, clock), RollingCount(window_s, clock)

    def succeeded(self) -> None:
        self.successes.inc()

    def allow(self) -> bool:
        if self.retries.value() >= max(self.floor, self.ratio * self.successes.value()):
            return False                    # a breaker, but for retries
        self.retries.inc()
        return True


# ---------------------------------------------------------------------------
# 43.4.1: breakers, and what the model is shown
# ---------------------------------------------------------------------------

class BreakerState(enum.Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class Breaker:
    """Closed; open after `threshold` failures in a row; half-open once the
    cooldown has passed, when exactly one caller is let through to find
    out. Unremarkable on purpose."""

    def __init__(self, threshold: int = 5, cooldown_s: float = 60.0, clock=None):
        self.threshold, self.cooldown, self.clock = threshold, cooldown_s, clock or _now
        self.failures = 0
        self.opened_at: float | None = None
        self.probe_at: float | None = None
        self.lock = threading.Lock()

    @property
    def state(self) -> BreakerState:
        if self.opened_at is None:
            return BreakerState.CLOSED
        if self.clock() - self.opened_at >= self.cooldown:
            return BreakerState.HALF_OPEN
        return BreakerState.OPEN

    def allow(self) -> bool:
        with self.lock:
            state = self.state
            if state is BreakerState.CLOSED:
                return True
            if state is BreakerState.OPEN:
                return False
            t = self.clock()                # half-open: one probe, and a lost probe expires
            if self.probe_at is not None and t - self.probe_at < self.cooldown:
                return False
            self.probe_at = t
            return True

    def record(self, ok: bool) -> None:
        with self.lock:
            if ok:
                self.failures, self.opened_at, self.probe_at = 0, None, None
                return
            self.failures += 1
            if self.probe_at is not None or self.failures >= self.threshold:
                self.opened_at, self.probe_at = self.clock(), None

    def retry_in(self) -> float:
        """Seconds until a caller will be let through again."""
        if self.opened_at is None:
            return 0.0
        return max(0.0, self.opened_at + self.cooldown - self.clock())


PRIMARY, FALLBACK = "model:primary", "model:fallback"


class _Rate:
    def __init__(self, window_s: float, clock):
        self.calls, self.errors = RollingCount(window_s, clock), RollingCount(window_s, clock)

    def note(self, ok: bool) -> None:
        self.calls.inc()
        if not ok:
            self.errors.inc()

    def value(self, at_least: int) -> float:
        n = self.calls.value()
        return self.errors.value() / n if n >= at_least else 0.0


class HealthView:
    """What the runtime knows about what it depends on: a breaker per tool
    and per provider, and the four signals section 43.7's controller reads.
    Everything here is fed by the layers that make the calls; nothing here
    makes one."""

    def __init__(self, *, threshold: int = 5, cooldown_s: float = 60.0, window_s: float = 60.0,
                 clock=None, quota=None, has_fallback: bool = False,
                 baseline_p95_s: float | None = None, min_calls: int = 10):
        self.threshold, self.cooldown, self.clock = threshold, cooldown_s, clock or _now
        self.quota, self.has_fallback, self.min_calls = quota, has_fallback, min_calls
        self.baseline_p95_s = baseline_p95_s
        self.breakers: dict[str, Breaker] = {}
        self.effectful = _Rate(window_s, self.clock)
        self.latencies: deque[float] = deque(maxlen=200)       # model turns, seconds
        self.tool_latencies: dict[str, deque] = {}
        self.lock = threading.Lock()

    def breaker(self, name: str) -> Breaker:
        with self.lock:
            if name not in self.breakers:
                self.breakers[name] = Breaker(self.threshold, self.cooldown, self.clock)
            return self.breakers[name]

    # -- fed by the tool plane and the gateway ------------------------------------
    def note_tool(self, name: str, ok: bool, *, effectful: bool, seconds: float = 0.0) -> None:
        if effectful:
            self.effectful.note(ok)
        if ok:
            self.tool_latencies.setdefault(name, deque(maxlen=200)).append(seconds)

    def note_model(self, provider: str, ok: bool, seconds: float = 0.0) -> None:
        self.breaker(provider).record(ok)
        if ok:
            self.latencies.append(seconds)

    def p95(self, tool: str) -> float | None:
        """The hedging threshold for a tool (43.3.3), once there is history."""
        xs = sorted(self.tool_latencies.get(tool, ()))
        return xs[int(0.95 * (len(xs) - 1))] if len(xs) >= 20 else None

    # -- read by the degradation controller -----------------------------------------
    @property
    def effectful_tool_error_rate(self) -> float:
        return self.effectful.value(self.min_calls)

    @property
    def primary_provider_down(self) -> bool:
        return self.breaker(PRIMARY).state is BreakerState.OPEN

    @property
    def fallback_provider_down(self) -> bool:
        return not self.has_fallback or self.breaker(FALLBACK).state is BreakerState.OPEN

    @property
    def token_refusal_rate(self) -> float:
        return self.quota.refusal_rate() if self.quota is not None else 0.0

    @property
    def p95_latency_ratio(self) -> float:
        xs = sorted(self.latencies)
        if not self.baseline_p95_s or len(xs) < self.min_calls:
            return 1.0
        return xs[int(0.95 * (len(xs) - 1))] / self.baseline_p95_s


def available_tools(reg: ToolRegistry, health: HealthView) -> list[dict]:
    return [d for d in reg.definitions()
            if health.breaker(d["name"]).state is not BreakerState.OPEN]


def unavailable_note(reg: ToolRegistry, health: HealthView, among: Iterable[str]) -> str | None:
    """The second refinement of 43.4.1: the name of what is missing, and
    not its schema, so that the model does not invent a reason or ask the
    user to do something it could ordinarily do itself."""
    up = {d["name"] for d in available_tools(reg, health)}
    down = sorted(n for n in among if n in reg and n not in up)
    if not down:
        return None
    return " ".join(f"`{n}` is temporarily unavailable." for n in down)


# ---------------------------------------------------------------------------
# 43.4.2: bulkheads
# ---------------------------------------------------------------------------

def default_caps(timeouts: dict[str, float], cap: int = 8,
                 slower_than_s: float = 10.0) -> dict[str, int]:
    """A cap on every tool that can hold a slot for a long time, from each
    tool's own timeout. It costs nothing on a good day and bounds the bad
    minute at `cap` slots."""
    return {name: cap for name, timeout_s in timeouts.items() if timeout_s > slower_than_s}


class Bulkheads:
    """Per-tool concurrency caps. Entering never waits: a caller that
    cannot get a slot is told so at once, which is the point."""

    def __init__(self, caps: dict[str, int] | None = None):
        self.caps = dict(caps or {})
        self.in_use: dict[str, int] = {}
        self.refused: dict[str, int] = {}
        self.lock = threading.Lock()

    def enter(self, name: str) -> bool:
        with self.lock:
            cap = self.caps.get(name)
            if cap is not None and self.in_use.get(name, 0) >= cap:
                self.refused[name] = self.refused.get(name, 0) + 1
                return False
            self.in_use[name] = self.in_use.get(name, 0) + 1
            return True

    def leave(self, name: str) -> None:
        with self.lock:
            self.in_use[name] -= 1


# ---------------------------------------------------------------------------
# 43.7: the capability ladder and the thing that drives it
# ---------------------------------------------------------------------------

class Mode(enum.IntEnum):
    """Ordered worst to best, so that `want < mode` reads as "worse"."""
    REFUSE = 0              # admission closed; runs in flight finish
    READ_ONLY = 1           # no effectful tools: the agent reports and does not act
    SINGLE_PROVIDER = 2     # the fallback provider only
    NARROW = 3              # the first two rungs of 42.4.2's ladder
    NO_SPECULATION = 4      # no hedging, no speculative work
    FULL = 5


class DegradationController:
    """Descend at once, as far as the evidence says. Ascend one rung at a
    time, and only after two consecutive healthy intervals."""

    def __init__(self, mode: Mode = Mode.FULL):
        self.mode, self.healthy_intervals = mode, 0

    def evaluate(self, health: HealthView) -> Mode:
        want = self._target_mode(health)
        if want < self.mode:                       # worse: go now
            self.healthy_intervals = 0
            self.mode = want
        elif want > self.mode:                     # better: prove it
            self.healthy_intervals += 1
            if self.healthy_intervals >= 2:
                self.mode = Mode(self.mode + 1)    # ONE rung at a time
                self.healthy_intervals = 0
        else:
            self.healthy_intervals = 0
        return self.mode

    def _target_mode(self, h: HealthView) -> Mode:
        if h.primary_provider_down and h.fallback_provider_down:
            return Mode.REFUSE
        if h.effectful_tool_error_rate > 0.20:  return Mode.READ_ONLY
        if h.primary_provider_down:             return Mode.SINGLE_PROVIDER
        if h.token_refusal_rate > 0.05:         return Mode.NARROW
        if h.p95_latency_ratio > 2.0:           return Mode.NO_SPECULATION
        return Mode.FULL


# ---------------------------------------------------------------------------
# 43.5: the budget hierarchy
# ---------------------------------------------------------------------------

class Resource(str, enum.Enum):
    USD = "usd"
    TOKENS = "tokens"
    STEPS = "steps"
    SECONDS = "seconds"
    TOOL_CALLS = "tool_calls"


_BUDGET_LOCK = threading.RLock()        # one lock: a reservation spans every level


@dataclass
class Allowance:
    """One level of the hierarchy: what this scope may use, what it has
    used, and what it has promised to work that is in progress. A resource
    with no limit at this level is unlimited at this level."""
    scope: str                                      # global | tenant | run | step | call
    limits: dict[Resource, float]
    spent: dict[Resource, float] = field(default_factory=dict)
    held: dict[Resource, float] = field(default_factory=dict)

    def remaining(self, kind: Resource) -> float:
        if kind not in self.limits:
            return math.inf
        return self.limits[kind] - self.spent.get(kind, 0.0) - self.held.get(kind, 0.0)

    def clamp_to(self, ceiling: dict[Resource, float]) -> "Allowance":
        """This allowance with what it has LEFT brought under `ceiling`. A
        resource it did not limit inherits the ceiling. (Left, not limit:
        a level that has already used some of what the ceiling counts must
        not have that use subtracted twice.)"""
        limits = dict(self.limits)
        for kind, most in ceiling.items():
            used = self.spent.get(kind, 0.0) + self.held.get(kind, 0.0)
            limits[kind] = min(limits.get(kind, math.inf), used + most)
        return replace(self, limits=limits)


@dataclass
class BudgetStack:
    levels: list[Allowance]          # global, tenant, run, step, call

    def remaining(self, kind: Resource) -> float:
        return min(b.remaining(kind) for b in self.levels)

    def remaining_all(self) -> dict[Resource, float]:
        return {k: self.remaining(k) for k in Resource if self.remaining(k) != math.inf}

    def child(self, own: Allowance) -> "BudgetStack":
        clamped = own.clamp_to(self.remaining_all())     # never exceeds parent
        return BudgetStack(self.levels + [clamped])

    def reserve(self, kind: Resource, amount: float) -> bool:
        """At every level, or at none."""
        with _BUDGET_LOCK:
            if amount > self.remaining(kind):
                return False
            for b in self.levels:
                b.held[kind] = b.held.get(kind, 0.0) + amount
            return True

    def settle(self, kind: Resource, reserved: float, actual: float) -> None:
        with _BUDGET_LOCK:
            for b in self.levels:
                b.held[kind] = b.held.get(kind, 0.0) - reserved
                b.spent[kind] = b.spent.get(kind, 0.0) + actual

    def breached(self) -> tuple[str, Resource] | None:
        """The outermost level with nothing left of something, if any."""
        for b in self.levels:
            for kind in b.limits:
                if b.remaining(kind) <= 0:
                    return b.scope, kind
        return None


# ---------------------------------------------------------------------------
# 43.6: invariants, and repair from the log
# ---------------------------------------------------------------------------

class Violation(str, enum.Enum):
    IMPOSSIBLE_COUNTERS = "impossible counters"
    TERMINAL_WITH_RESUME = "finished, and waiting for something"
    STATUS_DISAGREES = "the scheduler's status contradicts the agent's state"
    SPEND_IMPLAUSIBLE = "implausible spend"
    STRANDED_INTENT = "an effect from an earlier step was never settled"
    LEDGER_AHEAD = "the ledger records an effect from a step the state has not reached"
    PLAN_STRUCTURE = "the plan has a structural defect"
    DANGLING_ARTIFACT = "the plan consumes an artifact nothing provides"


class CorruptState(Exception):
    def __init__(self, run_id: str, violations: list[Violation]):
        super().__init__(f"{run_id}: " + "; ".join(v.value for v in violations))
        self.run_id, self.violations = run_id, violations


class Unrecoverable(Exception):
    pass


def _dangling(s: RunState) -> bool:
    made = {a.name for n in s.plan.nodes.values() for a in n.produces} | set(s.artifacts)
    return any(name not in made for n in s.plan.nodes.values() for name in n.consumes)


def check_invariants(s: RunState, max_input_tokens: float | None = None) -> list[Violation]:
    v = []
    if s.step < 0 or s.seq < s.step or s.snapshot_seq > s.seq:
        v.append(Violation.IMPOSSIBLE_COUNTERS)
    if s.status in FINISHED and s.resume is not None:
        v.append(Violation.TERMINAL_WITH_RESUME)
    if s.machine is not S.START and (           # a graph run never starts the machine
            (s.machine is S.ANSWERED) != (s.status is RunStatus.COMPLETED)
            or (s.machine in TERMINAL and s.status not in FINISHED)):
        v.append(Violation.STATUS_DISAGREES)
    spent = s.budget_spent
    if min(spent.input_tokens, spent.output_tokens) < 0 or (
            max_input_tokens is not None and spent.input_tokens > 1.5 * max_input_tokens):
        v.append(Violation.SPEND_IMPLAUSIBLE)
    if any(e.status == "intent" and e.step < s.step for e in s.effects):
        v.append(Violation.STRANDED_INTENT)       # section 39.3.1's window, left open
    if any(e.step > s.step for e in s.effects):
        v.append(Violation.LEDGER_AHEAD)
    if s.plan is not None and structural_checks(s.plan):
        v.append(Violation.PLAN_STRUCTURE)
    if s.plan is not None and _dangling(s):
        v.append(Violation.DANGLING_ARTIFACT)
    return v


def structural_checks(plan) -> list:
    from taskgraph import structural_checks as check       # section 32.6
    return check(plan)


RELIABILITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS quarantine (
    run_id      TEXT PRIMARY KEY,
    at          REAL NOT NULL,
    kept_seq    INTEGER NOT NULL,       -- the last event the run still has
    events      INTEGER NOT NULL,       -- how many were set aside
    held_uri    TEXT NOT NULL,          -- the events and ledger rows, verbatim
    lifted_at   REAL
);
CREATE TABLE IF NOT EXISTS human_replies (
    run_id      TEXT NOT NULL,
    fingerprint TEXT NOT NULL,          -- of the ask_human call being answered
    text        TEXT NOT NULL,
    at          REAL NOT NULL,
    PRIMARY KEY (run_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS budget_grants (
    run_id      TEXT NOT NULL,
    kind        TEXT NOT NULL,
    amount      REAL NOT NULL,
    granted_by  TEXT NOT NULL,
    at          REAL NOT NULL
);
"""


def ensure_schema(store) -> None:
    if not getattr(store, "_reliability_schema", False):
        with store.lock:
            store.db.executescript(RELIABILITY_SCHEMA)
        store._reliability_schema = True


def readable_events(store, run_id: str) -> tuple[list[Event], list[tuple]]:
    """The log up to the first event that will not decode or is out of
    sequence, and the raw rows after it. An event after a hole cannot be
    applied to anything."""
    from store import decode
    with store.lock:
        rows = store.db.execute("SELECT seq, kind, payload, at FROM run_events "
                                "WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    events: list[Event] = []
    for seq, kind, payload, at in rows:
        if seq != len(events) + 1:
            break
        try:
            events.append(Event(kind, at, decode(json.loads(payload)), seq))
        except (ValueError, KeyError, TypeError):
            break
    return events, rows[len(events):]


def fold(run_id: str, events: list[Event]) -> RunState:
    """Section 39.3.2's reducer over a log from the beginning: the state
    with no snapshot involved."""
    state = RunState.empty(run_id)
    for e in events:
        state = apply_event(state, e)
    return state


_HOUSEKEEPING = {"claimed", "released", "yielded"}


def recover(run_id: str, store) -> RunState:
    events, unreadable = readable_events(store, run_id)       # the durable truth
    ledger = store.effects(run_id)                            # a table of its own
    if _recovered_and_failed_again(events):
        raise Unrecoverable(f"{run_id}: recovered once already, and it did not help")
    for cutoff in range(len(events), 0, -1):
        try:
            candidate = fold(run_id, events[:cutoff])         # section 39.3.2
        except Exception:
            continue
        candidate.effects = [e for e in ledger if e.step <= candidate.step]
        if not check_invariants(candidate):
            set_aside = events[cutoff:], unreadable, [e for e in ledger if e.step > candidate.step]
            return _adopt(store, candidate, *set_aside)
    raise Unrecoverable(f"{run_id}: no prefix of its log is a state the runtime could have "
                        f"produced")                          # section 42.3.3's DLQ


def _recovered_and_failed_again(events: list[Event]) -> bool:
    for e in reversed(events):
        if e.kind == "recovered":
            return True
        if e.kind not in _HOUSEKEEPING:
            return False
    return False


def _adopt(store, state: RunState, tail: list[Event], unreadable: list[tuple],
           ledger_tail: list[EffectRecord]) -> RunState:
    """Make the recomputed state the run's state, in one transaction: the
    snapshots go (they are disposable, and one of them may be the damage),
    anything after the healthy prefix is set aside for a person and not
    deleted, the run row is rewritten from the state, and the log says
    what was done. A run that lost a tail continues read-only (43.6)."""
    from store import dumps
    ensure_schema(store)
    t = _now()
    lost = len(tail) + len(unreadable)
    waiting = state.status is RunStatus.SUSPENDED and state.resume is not None \
        and state.resume.kind in ("approval", "human")
    sets: dict[str, Any] = {}
    if state.status not in FINISHED and not waiting:
        sets = {"status": RunStatus.SUSPENDED}      # claimable at once, by anyone
    e = Event("recovered", t, {"set": sets, "set_aside": lost}, state.seq + 1)
    with store._atomic():
        if lost or ledger_tail:
            held = store.blobs.put(dumps({
                "events": [[x.seq, x.kind, x.payload, x.at] for x in tail],
                "unreadable": [list(r) for r in unreadable],
                "effects": [list(r.as_row()) for r in ledger_tail]}))
            store.db.execute(
                "INSERT OR REPLACE INTO quarantine (run_id, at, kept_seq, events, held_uri) "
                "VALUES (?,?,?,?,?)", (state.run_id, t, state.seq, lost, f"blob:{held}"))
            store.db.execute("DELETE FROM run_events WHERE run_id=? AND seq>?",
                             (state.run_id, state.seq))
            store.db.execute("DELETE FROM run_effects WHERE run_id=? AND step>?",
                             (state.run_id, state.step))
        store.db.execute("DELETE FROM run_snapshots WHERE run_id=?", (state.run_id,))
        state = apply_event(state, e)
        state.snapshot_seq = 0
        claimable = "status" in sets
        store.db.execute(
            "UPDATE runs SET status=?, machine=?, seq=?, snapshot_seq=0, "
            " resume_at=CASE WHEN ? THEN ? ELSE resume_at END, "
            " resume_key=?, worker_id=CASE WHEN ? THEN NULL ELSE worker_id END, updated_at=? "
            "WHERE run_id=?",
            (state.status.value, state.machine.value, state.seq, claimable, t,
             state.resume.key if state.resume else None, claimable, t, state.run_id))
        store._insert_events(state.run_id, [e])
    return state


def read_only_runs(store) -> set[str]:
    ensure_schema(store)
    with store.lock:
        return {r[0] for r in store.db.execute(
            "SELECT run_id FROM quarantine WHERE lifted_at IS NULL")}


def lift_quarantine(store, run_id: str) -> None:
    """A person has looked at what was set aside and decided the run may
    act again."""
    ensure_schema(store)
    with store.lock:
        store.db.execute("UPDATE quarantine SET lifted_at=? WHERE run_id=?", (_now(), run_id))


def audit(store, run_id: str) -> bool:
    """Does the state a worker would load equal the state the log says?
    A snapshot that is wrong and plausible passes every invariant; this is
    the check that finds it, at the price of one replay."""
    events, unreadable = readable_events(store, run_id)
    if unreadable:
        return False
    loaded, folded = durable.load(store, run_id), fold(run_id, events)
    folded.effects, folded.snapshot_seq = loaded.effects, loaded.snapshot_seq
    return loaded == folded


# ---------------------------------------------------------------------------
# 43.8: escalation
# ---------------------------------------------------------------------------

def approach(call: ToolCall) -> tuple:
    """What was tried, as distinct from what it was tried on: the tool and
    the shape of its arguments. Reading three different files is one
    approach; reading, searching and listing are three."""
    return (call.name, tuple(sorted(call.arguments)))


def out_of_ideas(messages: list[Message], k: int = 3) -> bool:
    """The last k tool calls all failed, and no two of them tried the same
    thing. Repeating one approach is a loop, and section 11.6.2 has that.
    Exhausting k different ones means the task as understood cannot be
    done from here, and the next attempt is a cost with no upside."""
    calls = {c.id: c for m in messages if m.role == "assistant" for c in m.tool_calls}
    tried: list[tuple] = []
    for m in reversed(messages):
        if m.role != "tool" or m.tool_call_id not in calls:
            continue
        if not (m.content or "").startswith("ERROR"):
            break                               # something worked; the streak is over
        tried.append(approach(calls[m.tool_call_id]))
        if len(tried) == k:
            break
    return len(tried) == k and len(set(tried)) == k


def worth_asking(p_alone: float, value_usd: float, more_usd: float,
                 human_usd: float = 2.50, p_human: float = 0.95) -> bool:
    """Escalation as a priced action (43.8, by 34.4's arithmetic): ask when
    the expected value of asking, net of what an interruption costs, beats
    the expected value of carrying on, net of what carrying on costs."""
    return p_human * value_usd - human_usd > p_alone * value_usd - more_usd


ASK_HUMAN = Tool(
    name="ask_human",
    description=("Ask a person a question you cannot answer with the tools you have. "
                 "The run stops until they reply, which may take hours. Use it when you "
                 "have tried different approaches and none has worked, not as a first resort."),
    schema={"type": "object", "properties": {"question": {"type": "string"}},
            "required": ["question"], "additionalProperties": False},
    handler=lambda question: tool_error(
        "ask_human is not connected in this deployment",
        because="no escalation desk was configured",
        now_what="say what you could not do and stop"),
)
ASK_HUMAN_EFFECT = Effect(Effect.READ, requires_approval=True)     # it suspends the run


def with_ask_human(plane: ToolPlane) -> ToolPlane:
    """The same plane with ask_human in its registry, declared as a tool
    that needs a person before it returns."""
    return ToolPlane(ToolRegistry(plane.registry.all() + [ASK_HUMAN]),
                     {**plane.effects, ASK_HUMAN.name: ASK_HUMAN_EFFECT}, plane.verifiers,
                     plane.refetchers, plane.versions, plane.resources, plane.deadlines,
                     plane.uncancellable)


class Escalations:
    """Waiting for a person is not a terminal state (43.8). Every wait gets
    a deadline, and what happens at the deadline is decided when the wait
    begins: the run is asked to stop, with the reason, and its partial work
    stays on record. The timer is one of 42.6's rows, so the wait itself
    costs nothing."""

    def __init__(self, store, timers, *, deadline_s: float = 24 * 3600.0):
        self.store, self.timers, self.deadline_s = store, timers, deadline_s
        ensure_schema(store)

    def open(self, state: RunState, reason: str) -> None:
        """Arm the deadline for a wait that began at `state.seq`. If the
        run has moved on by the time it fires, it does nothing."""
        self.timers.set(f"escalation:{state.run_id}:{state.seq}", state.run_id,
                        _now() + self.deadline_s, "deadline",
                        {"if_seq": state.seq, "reason": f"nobody answered in time: {reason}"})

    def answer(self, run_id: str, text: str, policy=None) -> bool:
        """A person replied. If the model asked (ask_human), the reply is
        that call's result and the approval the run is waiting on is given.
        If the runtime parked the run, the reply enters as a fact that
        changed (39.4's channel) and the run becomes claimable."""
        state = durable.load(self.store, run_id)
        if state.status is not RunStatus.SUSPENDED:
            return False
        asked = [c for c in state.pending_calls if c.name == ASK_HUMAN.name]
        t = _now()
        if asked and state.machine is S.AWAITING_APPROVAL and policy is not None:
            with self.store.lock:
                for c in asked:
                    self.store.db.execute(
                        "INSERT OR REPLACE INTO human_replies (run_id, fingerprint, text, at) "
                        "VALUES (?,?,?,?)", (run_id, call_fingerprint(c), text, t))
            policy.decide(state.resume.key, True)           # wakes the run
            return True
        with self.store._atomic():
            self.store.db.execute("UPDATE runs SET seq=?, resume_at=?, updated_at=? "
                                  "WHERE run_id=?", (state.seq + 1, t, t, run_id))
            self.store._insert_events(run_id, [Event("fact_changed", t, {
                "note": f"A person has answered your request for help: {text}",
                "set": {"resume": None}}, state.seq + 1)])
        return True

    def reply(self, run_id: str, call: ToolCall) -> str:
        with self.store.lock:
            row = self.store.db.execute(
                "SELECT text FROM human_replies WHERE run_id=? AND fingerprint=?",
                (run_id, call_fingerprint(call))).fetchone()
        return row[0] if row else "The request was approved, and nobody wrote a reply."


# ---------------------------------------------------------------------------
# 43.9: the number
# ---------------------------------------------------------------------------

def wasted_spend(runs: Iterable[tuple[RunStatus, float]]) -> float:
    """Of everything spent on runs that have ended, the fraction spent on
    runs that ended with nothing: failed, cancelled, reaped. A run that is
    still going, or parked, has wasted nothing yet."""
    ended = [(status, spend) for status, spend in runs if status in FINISHED]
    total = sum(spend for _, spend in ended)
    lost = sum(spend for status, spend in ended if status is not RunStatus.COMPLETED)
    return lost / total if total else 0.0


def run_spend(store, price=lambda spend: float(spend.input_tokens + spend.output_tokens)):
    """(status, spend) for every run in the store, for wasted_spend. The
    default price is one unit per token."""
    with store.lock:
        ids = [r[0] for r in store.db.execute("SELECT run_id FROM runs")]
    out = []
    for run_id in ids:
        state = durable.load(store, run_id)
        out.append((state.status, price(state.budget_spent)))
    return out


# ---------------------------------------------------------------------------
# Wiring: the three places a run touches something that can fail
# ---------------------------------------------------------------------------

class Budgets:
    """The budget hierarchy for a durable run (43.5). The levels above the
    run are objects shared by every run in this process. The run's own
    level is rebuilt from durable state before each step: what it has
    spent is in its RunState, and what it has been granted is a table, so
    a top-up survives a restart and a grant is a row a person can audit."""

    def __init__(self, store, run_limits: dict[Resource, float],
                 parents: list[Allowance] | None = None, max_output_tokens: int = 4_000):
        self.store, self.run_limits = store, run_limits
        self.parents = parents or []
        self.max_output_tokens = max_output_tokens
        ensure_schema(store)

    def limits_for(self, run_id: str) -> dict[Resource, float]:
        limits = dict(self.run_limits)
        with self.store.lock:
            for kind, amount in self.store.db.execute(
                    "SELECT kind, SUM(amount) FROM budget_grants WHERE run_id=? GROUP BY kind",
                    (run_id,)):
                limits[Resource(kind)] = limits.get(Resource(kind), 0.0) + amount
        return limits

    @staticmethod
    def spent(state: RunState) -> dict[Resource, float]:
        b = state.budget_spent
        return {Resource.TOKENS: float(b.input_tokens + b.output_tokens),
                Resource.STEPS: float(state.step)}

    def stack(self, state: RunState) -> BudgetStack:
        own = Allowance("run", self.limits_for(state.run_id), spent=self.spent(state))
        return BudgetStack(list(self.parents)).child(own) if self.parents \
            else BudgetStack([own])

    def estimate(self, ctx) -> dict[Resource, float]:
        """What the next model turn will use, known before it is taken: the
        context about to be sent, the most the reply may be, one step."""
        prompt = sum(len(m.content or "") for m in ctx.messages) // 4
        return {Resource.TOKENS: float(prompt + self.max_output_tokens), Resource.STEPS: 1.0}

    def grant(self, run_id: str, kind: Resource, amount: float, by: str) -> None:
        """More allowance for one run, on the record, and the run woken."""
        with self.store.lock:
            self.store.db.execute(
                "INSERT INTO budget_grants (run_id, kind, amount, granted_by, at) "
                "VALUES (?,?,?,?,?)", (run_id, kind.value, amount, by, _now()))
        self.store.release(run_id)


@dataclass
class Reliability:
    """Everything this chapter adds, as one object the runtime is handed."""
    health: HealthView = field(default_factory=HealthView)
    retries: RetryBudget = field(default_factory=RetryBudget)
    bulkheads: Bulkheads = field(default_factory=Bulkheads)
    controller: DegradationController = field(default_factory=DegradationController)
    budgets: Budgets | None = None
    escalations: Escalations | None = None
    attempts: int = 3                       # per call, in the one layer that retries
    base_s: float = 0.25
    cap_s: float = 8.0
    interval_s: float = 30.0                # how often the controller looks
    spread_s: float = 10.0                  # runs sent away by a breaker return over this long
    sleep: Callable[[float], None] = time.sleep
    rng: random.Random = field(default_factory=random.Random)
    clock: Callable[[], float] = _now
    evaluated_at: float = -math.inf
    worst: dict[str, Mode] = field(default_factory=dict)       # run -> worst mode it ran under
    unsettled: set[str] = field(default_factory=set)            # keys sent and never answered

    @property
    def mode(self) -> Mode:
        return self.controller.mode

    def tick(self) -> Mode:
        """Let the controller look, at most once per interval."""
        t = self.clock()
        if t - self.evaluated_at >= self.interval_s:
            self.evaluated_at = t
            self.controller.evaluate(self.health)
        return self.controller.mode

    def backoff(self, attempt: int, retry_after: float | None = None) -> float:
        """Full jitter, and the far side's own advice first (24.2.2)."""
        return retry_after or self.rng.uniform(0, min(self.cap_s, self.base_s * 2 ** (attempt - 1)))

    def read_only(self, store, run_id: str) -> bool:
        return self.mode <= Mode.READ_ONLY or run_id in read_only_runs(store)

    def degraded(self, run_id: str) -> Mode | None:
        """The worst mode this run took a step under, if it was not FULL:
        what a response has to say about itself (43.7)."""
        return self.worst.get(run_id)


class GuardedPlane(ToolPlane):
    """Chapter 39's tool plane with the breaker, the bulkhead and the one
    retry loop in front of every call. It is the right layer for all three
    because it is the layer that knows a tool's declared effect, and so
    knows whether a second attempt is safe."""

    def __init__(self, inner: ToolPlane, rel: Reliability):
        super().__init__(inner.registry, inner.effects, inner.verifiers, inner.refetchers,
                         inner.versions, inner.resources, inner.deadlines, inner.uncancellable)
        self.rel = rel

    def definitions(self, cap) -> list[dict]:
        up = {d["name"] for d in available_tools(self.registry, self.rel.health)}
        return [d for d in super().definitions(cap) if d["name"] in up]

    def execute(self, call: ToolCall, cap, *, idempotency_key: str | None = None) -> str:
        name, rel = call.name, self.rel
        refusal, passing = self._refuse(call, cap)  # everything that sends nothing
        if refusal is not None:
            if idempotency_key is not None and idempotency_key in rel.unsettled:
                # An earlier attempt under this key was sent and never
                # answered. "Not sent this time" does not make that a
                # failure, and the model must not be told it was one.
                raise Ambiguous(name, RuntimeError("an earlier attempt is unaccounted for"),
                                settles_itself=passing)
            return refusal
        if name == ASK_HUMAN.name and rel.escalations is not None:
            return rel.escalations.reply(cap.run_id, call)
        try:
            return self._attempts(call, cap, idempotency_key, rel.health.breaker(name))
        finally:
            rel.bulkheads.leave(name)

    def _refuse(self, call: ToolCall, cap) -> tuple[str | None, bool]:
        """The answers this layer gives without touching the far side, and
        whether the reason is one that passes by itself: the capability's
        and the schema's (44.3) do not; the breaker's (43.4.1) and the
        bulkhead's (43.4.2) do. (None, _) means the call goes ahead,
        holding a slot."""
        name, rel = call.name, self.rel
        if name not in cap.tools or name not in self.registry:
            return super().execute(call, cap), False
        if (invalid := self.invalid(call)) is not None:
            return invalid, False
        if name == ASK_HUMAN.name and rel.escalations is not None:
            return None, False                      # answered by the desk; no slot to hold
        if not rel.health.breaker(name).allow():
            return tool_error(f"{name} is temporarily unavailable",
                              because="it has been failing and is being left alone to recover",
                              now_what="use another tool, or say what you could not do"), True
        if not rel.bulkheads.enter(name):
            return tool_error(f"{name} is at its concurrency limit",
                              because="too many calls to it are already in progress",
                              now_what="do something else first and come back to this"), True
        return None, False

    def _attempts(self, call: ToolCall, cap, key: str | None, breaker: Breaker) -> str:
        name, rel = call.name, self.rel
        effectful = self.effect_class(name) != Effect.READ
        safe = not effectful or (self.is_idempotent(name) and key is not None)
        keyed = ToolCall(call.id, name, {**call.arguments, "idempotency_key": key}) \
            if key is not None else call
        attempt = 0
        while True:
            attempt += 1
            started = rel.clock()
            try:
                out = self.registry.attempt(keyed)
            except Transient as exc:
                breaker.record(False)
                rel.health.note_tool(name, False, effectful=effectful)
                if effectful and key is not None:
                    rel.unsettled.add(key)          # sent, and nobody answered
                if safe and attempt < rel.attempts and breaker.state is not BreakerState.OPEN \
                        and rel.retries.allow():
                    rel.sleep(rel.backoff(attempt, exc.retry_after))
                    continue
                if effectful:
                    raise Ambiguous(name, exc) from exc     # 24.2.1: it may have happened
                return tool_error(
                    f"{name} failed",
                    because=f"{exc or type(exc).__name__}; tried {attempt} time(s)",
                    now_what="do not call it again now; use another tool or report this")
            else:
                # An ERROR the tool chose to return is the tool working.
                breaker.record(True)
                rel.retries.succeeded()
                rel.health.note_tool(name, True, effectful=effectful,
                                     seconds=rel.clock() - started)
                if key in rel.unsettled and out.startswith("ERROR"):
                    # An error in answer to a retry says nothing about the
                    # attempt before it, which may be why this one failed.
                    raise Ambiguous(name, RuntimeError(out.splitlines()[0]),
                                    settles_itself=False)
                rel.unsettled.discard(key)          # the far side has answered for this key
                return out


class Ambiguous(Exception):
    """A write whose outcome nobody knows. `settles_itself` says whether
    trying again later can find out (nobody answered; a breaker is open)
    or cannot (the far side answered a retry with an error, or the run may
    no longer make the call), in which case only the far side's own record
    or a person can say."""

    def __init__(self, tool: str, cause: BaseException, settles_itself: bool = True):
        super().__init__(f"{tool} may or may not have happened: {cause}")
        self.tool, self.settles_itself = tool, settles_itself


def transient(exc: BaseException) -> bool:
    """Section 24.1's first class, for failures that did not arrive
    labelled: a timeout, a connection refused or reset, a 5xx."""
    if isinstance(exc, Transient):
        return True
    code = getattr(exc, "code", None)               # urllib.error.HTTPError and its kin
    if isinstance(code, int):
        return code >= 500 or code == 408
    return isinstance(exc, (TimeoutError, ConnectionError, urllib.error.URLError))


def _retry_after(exc: BaseException, default: float = 5.0) -> float:
    try:
        return float(exc.headers.get("Retry-After", default))
    except (AttributeError, TypeError, ValueError):
        return default


class Unusable(Exception):
    """The model keeps answering this run with something nobody can use."""


class ReliableGateway:
    """The model side. A provider that is failing is not retried by this
    layer and not reported as a failed step: the run backs off, holding no
    worker, exactly as it does for a 429, for as long as the breaker or
    the retry budget says. With a fallback configured, that is tried
    first."""

    def __init__(self, inner, rel: Reliability, fallback=None,
                 registry: ToolRegistry | None = None, store=None):
        self.inner, self.rel, self.fallback = inner, rel, fallback
        self.registry, self.store = registry, store
        self.unreadable: dict[str, int] = {}        # run -> unusable answers in a row
        rel.health.has_fallback = fallback is not None

    def complete(self, req, cap):
        req = self._with_notes(req, cap)
        for provider, gateway in ((PRIMARY, self.inner), (FALLBACK, self.fallback)):
            if gateway is None or not self.rel.health.breaker(provider).allow():
                continue
            started = self.rel.clock()
            try:
                completion = gateway.complete(req, cap)
            except RateLimited:
                raise                               # 42.5.2: it never happened
            except MalformedToolCall as exc:        # 44.4: an answer nobody can read
                again = self._unreadable(cap.run_id, exc)
                again.billed = Spend(getattr(exc, "input_tokens", 0),     # and it was paid for
                                     getattr(exc, "output_tokens", 0))
                raise again from exc
            except Exception as exc:
                if getattr(exc, "code", None) == 429:           # an HTTP client's 429
                    raise RateLimited(_retry_after(exc)) from exc
                if not transient(exc):
                    raise                           # a 400 is a bug, not weather
                self.rel.health.note_model(provider, False)
                continue
            self.rel.health.note_model(provider, True, self.rel.clock() - started)
            self.rel.retries.succeeded()
            self.unreadable.pop(cap.run_id, None)
            return completion
        raise RateLimited(self._wait())

    def _unreadable(self, run_id: str, exc: Exception) -> Exception:
        """The provider answered and the answer could not be used. That is
        not the provider failing, so no breaker hears of it. Asking again
        usually works, and costs a retry. A third unusable answer in a row
        to the same run is something about this run, and a person gets it."""
        n = self.unreadable[run_id] = self.unreadable.get(run_id, 0) + 1
        if n >= 3 or not self.rel.retries.allow():
            del self.unreadable[run_id]
            return Unusable(f"the model's answer could not be used, {n} time(s) running: {exc}")
        return RateLimited(0.0)

    def _wait(self) -> float:
        """How long a run should stay away. A breaker that is not closed
        says so itself, and the runs it sent away come back spread out and
        not together. Otherwise the next attempt is a retry and spends the
        budget; with none left, the run stays away for most of a cooldown."""
        rel = self.rel
        breaker = rel.health.breaker(PRIMARY)
        if breaker.state is not BreakerState.CLOSED:
            return breaker.retry_in() + rel.rng.uniform(0, rel.spread_s)
        if not rel.retries.allow():
            return rel.health.cooldown * rel.rng.uniform(0.5, 1.0)
        return max(rel.backoff(max(1, breaker.failures)), 0.001)

    def _with_notes(self, req, cap):
        notes = []
        if self.registry is not None:
            down = unavailable_note(self.registry, self.rel.health, cap.tools)
            if down:
                notes.append(down)
        if self.store is not None and self.rel.read_only(self.store, cap.run_id):
            notes.append("This run is read-only: tools that change anything are not "
                         "available. Work out what should be done, say so, and stop.")
        if not notes or not req.messages or req.messages[0].role != "system":
            return req
        head = replace(req.messages[0],
                       content=(req.messages[0].content or "") + "\n\n" + " ".join(notes))
        return replace(req, messages=[head] + list(req.messages[1:]))


class ReliableKernel:
    """The step boundary. Before a transition: are the state's invariants
    intact, is there budget for what the step is about to spend, has the
    run run out of ideas, and what may it touch in the current mode. Then
    Chapter 39's kernel, untouched, takes the step."""

    def __init__(self, inner, rel: Reliability):
        self.inner, self.rel, self.store = inner, rel, inner.store

    def advance(self, ctx):
        rel, rs = self.rel, ctx.state
        bad = check_invariants(rs, ctx.budget.max_input_tokens)         # 43.6
        if bad:
            raise CorruptState(rs.run_id, bad)      # the worker's last resort recovers it
        mode = rel.tick()
        if mode < Mode.FULL and rel.worst.get(rs.run_id, Mode.FULL) > mode:
            rel.worst[rs.run_id] = mode
            ctx.trace.note("degraded", mode=mode.name)
        if rel.read_only(self.store, rs.run_id):                        # 43.7
            reads = {n for n in ctx.capability.tools
                     if self.inner.tools.effect_class(n) == Effect.READ}
            ctx.capability = ctx.capability.narrow(tools=reads)
        if rs.machine is not S.AWAITING_MODEL:
            for rec in rs.effects:                  # the ledger says what is unsettled
                if rec.step == rs.step:
                    (rel.unsettled.add if rec.status in ("intent", "unknown")
                     else rel.unsettled.discard)(rec.idempotency_key)
            try:
                return self.inner.advance(ctx)
            except Ambiguous as unknown:                                # 43.3.1
                return self._put_down(ctx, unknown)

        if rel.escalations is not None and out_of_ideas(ctx.messages) \
                and not _just_answered(self.store, rs):                 # 43.8
            return self._park(ctx, "three different approaches have failed")
        if rel.budgets is None:
            return self._turn(ctx)
        stack, want = rel.budgets.stack(rs), rel.budgets.estimate(ctx)  # 43.5
        held: dict[Resource, float] = {}
        for kind, amount in want.items():
            if not stack.reserve(kind, amount):
                for k, a in held.items():
                    stack.settle(k, a, 0.0)
                return self._park(ctx, f"needs_budget: {kind.value}")
            held[kind] = amount
        before = Budgets.spent(rs)
        try:
            ctx = self._turn(ctx)
        finally:
            after = Budgets.spent(ctx.state)
            for kind, amount in held.items():
                stack.settle(kind, amount, after[kind] - before[kind])
        return ctx

    def _turn(self, ctx):
        """One model turn. An answer that cannot be used is asked for again
        by the gateway; when it gives up, the run is parked for a person
        and is not a dead letter, because nothing about the runtime broke."""
        try:
            return self.inner.advance(ctx)
        except Unusable as why:
            ctx.state.budget_spent = ctx.state.budget_spent.plus(why.billed)
            return self._park(ctx, str(why))

    def after_commit(self, ctx) -> None:
        self.inner.after_commit(ctx)
        rs = ctx.state
        if self.rel.escalations is not None and rs.machine is S.AWAITING_APPROVAL \
                and rs.status is RunStatus.SUSPENDED:
            self.rel.escalations.open(rs, "approval")       # a deadline for the person, too

    def _put_down(self, ctx, unknown: Ambiguous):
        """An effect whose outcome nobody knows is exactly what a crash in
        the middle of an effect leaves behind: an intent in the ledger and
        a step that did not commit. So do on purpose what a crash does by
        accident. Stop here, give the run back, and let resumption's
        reconciliation (39.4) settle it: ask the far side, or repeat under
        the recorded key, or wait for a person."""
        ctx.trace.note("ambiguous_effect", tool=unknown.tool)
        if not unknown.settles_itself and not self.inner.tools.has_verify(unknown.tool):
            return self._park(ctx, f"unresolved effect: {unknown.tool} at step "
                                   f"{ctx.state.step} may or may not have completed")
        wait = max(self.rel.backoff(2), self.rel.health.breaker(unknown.tool).retry_in())
        self.store.yield_run(ctx.state.run_id, ctx.lease.worker_id, not_before=wait)
        ctx.state.status = RunStatus.SUSPENDED
        return ctx

    def _park(self, ctx, reason: str):
        """Suspend, do not kill (43.5): the work so far is on record and
        the run can be continued by whoever answers."""
        ctx.state.status = RunStatus.SUSPENDED
        ctx.state.resume = Resume.human(reason=reason)
        self.store.park(ctx.state, ctx.lease)
        if self.rel.escalations is not None:
            self.rel.escalations.open(ctx.state, reason)
        return ctx


def _just_answered(store, rs: RunState) -> bool:
    """A person has replied since the streak of failures: let the model
    read the reply before deciding it is out of ideas again."""
    with store.lock:
        row = store.db.execute(
            "SELECT kind FROM run_events WHERE run_id=? AND kind NOT IN "
            "('claimed','released','yielded') ORDER BY seq DESC LIMIT 1", (rs.run_id,)).fetchone()
    return bool(row) and row[0] == "fact_changed"


def reliable(deps, rel: Reliability, fallback=None):
    """Chapter 39's Deps with the tool plane, the gateway and the kernel
    wrapped. Everything else, the worker loop included, is unchanged."""
    tools = GuardedPlane(deps.tools, rel)
    gateway = ReliableGateway(deps.gateway, rel, fallback, registry=tools.registry,
                              store=deps.store)
    return replace(deps, tools=tools, gateway=gateway,
                   cfg=replace(deps.cfg, reliability=rel))


def admit_reliably(req, health, deps, rel: Reliability):
    """42.8's admission with the bottom rung in front of it: when nothing
    the agent needs is answering, new work is refused and told when to
    come back, and runs in flight are left to finish."""
    from queues import Admission, admit
    if rel.mode is Mode.REFUSE:
        return Admission.reject("dependencies unavailable",
                                retry_after=rel.health.breaker(PRIMARY).retry_in())
    return admit(req, health, deps)


# ---------------------------------------------------------------------------
# 43.3.3: hedging, for the one kind of call where it pays
# ---------------------------------------------------------------------------

class NotHedgeable(Exception):
    pass


async def hedged(call: ToolCall, ctx, p95_s: float) -> str:
    """Only for reads (43.3.3). The second request is a duplicate, not a
    retry: the first is still running."""
    if ctx.tools.effect_class(call.name) != Effect.READ:
        raise NotHedgeable(call.name)
    send = lambda: asyncio.ensure_future(
        asyncio.to_thread(ctx.tools.execute, call, ctx.capability))
    first = send()
    done, _ = await asyncio.wait({first}, timeout=p95_s)
    if done:
        return first.result()
    if not ctx.retry_budget.allow():        # a hedge spends the same budget
        return await first
    second = send()
    done, pending = await asyncio.wait({first, second},
                                       return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()                       # section 41.4: safe, these are reads
    return next(iter(done)).result()
