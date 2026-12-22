"""durable.py: Chapter 39's durable kernel, on Chapter 18's machine.

What is printed in the book and held identical here by tests/test_listings.py:
RunStatus and Lease (38.4), Capability (23.2.2), idempotency_key (20.3.2),
RunState and RunContext (39.2), EffectRecord and effectful_step (39.3.1),
load and maybe_snapshot (39.3.2), resume, rebuild_messages, reconcile_effects
and reconcile_world (39.4), the migration registry (39.6), step_and_emit,
apply_event and DurableKernel (39.7), the kill switch (39.8), still_wanted
(39.9). The store is in store.py; the book prints its three statements for
Postgres and this repository runs them on SQLite.

The shape, in one paragraph. Chapter 18's step() is the decider and is used
unchanged, through MachineView, which presents the durable state plus the
derived message list under the field names step() was written against.
step_and_emit runs it on a copy, records what changed as events, and builds
the new state by applying those events with apply_event. Replay applies the
same events with the same function and consults no configuration, no policy
and no model, which is why a deploy between suspend and resume cannot make a
run replay differently.
"""
from __future__ import annotations

import contextvars
import copy
import dataclasses
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import Enum
from hashlib import sha256
from typing import Any, Callable, Iterable

from model import Message, ToolCall, Completion, complete
from tools import ToolRegistry
from trace import Trace
from agent import Budget, call_fingerprint
from machine import S, TERMINAL, step, RateLimited, approval_key
from context import AssembledContext, make_assembler
from contract import violations

# Types the printed annotations name. Each is a chapter of its own later.
Principal = str
Limit = float
TaskGraph = Any                     # section 32.3
StateStore = Any                    # store.py
ModelGateway = Any                  # Gateway, below; Chapter 97 in full
PolicyEngine = Any                  # Chapter 65 in full
Deps = Any                          # the Deps dataclass, below

LEASE_TTL = 30.0
CURRENT_SCHEMA_VERSION = 4


# --- 38.4 -------------------------------------------------------------------
class RunStatus(str, Enum):
    CREATED   = "created"      # exists, not started
    RUNNING   = "running"      # a worker holds it
    SUSPENDED = "suspended"    # waiting; no worker; section 18.4.1
    COMPLETED = "completed"    # terminal, succeeded
    FAILED    = "failed"       # terminal, did not succeed
    CANCELLED = "cancelled"    # terminal, stopped deliberately
    ORPHANED  = "orphaned"     # a worker held it and died      <- new
    REAPED    = "reaped"       # cleaned up after being orphaned <- new


@dataclass
class Lease:
    run_id: str
    worker_id: str
    expires_at: float          # renewed by the worker every few seconds


class Cancelled(Exception):
    """Raised where a run notices it has been asked to stop (Chapter 41).
    Not asyncio.CancelledError: this one carries a reason and means the RUN
    is being cancelled, not merely that some task stopped waiting."""


UNKNOWN = object()      # ToolPlane.resources_touched: "this tool has not said" (41.2.1)


class LeaseLost(Exception):
    pass


class ConcurrentModification(Exception):
    def __init__(self, run_id: str, *, expected_seq: int):
        super().__init__(f"{run_id}: expected seq {expected_seq}; another worker advanced it")
        self.run_id, self.expected_seq = run_id, expected_seq


# --- 23.2.2 -----------------------------------------------------------------
@dataclass(frozen=True)
class Capability:
    run_id: str
    principal: Principal
    tools: frozenset[str]
    resources: frozenset[str]          # e.g. {"customer:cus_881"}
    limits: dict[str, Limit]
    expires_at: float

    def narrow(self, *, tools: set[str] | None = None,
               resources: set[str] | None = None,
               ttl: float | None = None) -> "Capability":
        """Delegation may only shrink. There is no widen()."""
        return replace(
            self,
            tools=self.tools & (tools if tools is not None else self.tools),
            resources=(self.resources
                       & (resources if resources is not None else self.resources)),
            expires_at=min(self.expires_at,
                           time.time() + ttl if ttl else self.expires_at),
        )

    def permits(self, tool: str, resource: str) -> bool:
        return (time.time() < self.expires_at and tool in self.tools
                and resource in self.resources)

    def child_env(self) -> dict[str, str]:
        """All that a sandboxed handler learns about who called it."""
        return {"RUN_ID": self.run_id, "CAP_EXPIRES_AT": str(self.expires_at)}


# --- 20.3 -------------------------------------------------------------------
@dataclass(frozen=True)
class Effect:
    """A tool's declared effect (20.3). Undeclared tools are treated as
    destructive, which is the safe way to be wrong."""
    klass: str
    idempotent_with_key: bool = False
    requires_approval: bool = False

    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


def idempotency_key(run_id: str, call: ToolCall) -> str:
    """Stable across retries of the same logical action, different across
    two deliberate calls with the same arguments."""
    canonical = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
    return sha256(f"{run_id}:{call.id}:{call.name}:{canonical}".encode()).hexdigest()


# --- small durable value types (not printed) ----------------------------------
@dataclass(frozen=True)
class Spend:
    input_tokens: int = 0
    output_tokens: int = 0

    def plus(self, other: "Spend") -> "Spend":
        return Spend(self.input_tokens + other.input_tokens,
                     self.output_tokens + other.output_tokens)


@dataclass(frozen=True)
class Resume:
    """What a suspended run is waiting on."""
    kind: str                       # timer | approval | human
    at: float | None = None         # timer: wake at
    key: str | None = None          # approval: the request id
    reason: str = ""

    @classmethod
    def timer(cls, at: float) -> "Resume":
        return cls("timer", at=at)

    @classmethod
    def approval(cls, key: str) -> "Resume":
        return cls("approval", key=key)

    @classmethod
    def human(cls, reason: str) -> "Resume":
        return cls("human", reason=reason)


@dataclass(frozen=True)
class ArtifactRef:
    name: str
    uri: str
    sha256: str
    bytes: int


@dataclass
class Fact:
    name: str
    kind: str                       # keys VOLATILITY
    value: Any
    gone: bool = False


@dataclass
class PinnedFacts:
    """Section 27.3.2's pinned block, plus the volatile facts 39.4 re-checks."""
    identifiers: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    commitments: list[str] = field(default_factory=list)
    open_errors: list[str] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)      # since the last resume

    def mark_gone(self, fact: Fact) -> None:
        if fact.gone:
            return                          # said once already
        fact.gone = True
        self.changes.append(f"{fact.name} no longer exists (it was {fact.value!r})")

    def replace(self, fact: Fact, current: Any) -> None:
        self.changes.append(f"{fact.name} changed from {fact.value!r} to {current!r}")
        fact.value = current


# Seconds after which a fact of each kind is re-fetched on resume (39.4).
VOLATILITY = {"price": 300.0, "inventory": 300.0, "ticket": 3600.0, "document": 86400.0}


# --- 39.3.1: the ledger ---------------------------------------------------------
@dataclass
class EffectRecord:
    run_id: str
    step: int
    tool: str
    fingerprint: str                     # section 11.6.2
    idempotency_key: str                 # stored, never recomputed (39.8)
    effect_class: str
    at: float
    status: str = "intent"               # intent | ok | failed | unknown
    finished_at: float | None = None
    result_sha256: str | None = None     # the observation, by reference
    compensation: str | None = None
    summary: str = ""

    def as_row(self) -> tuple:
        return (self.run_id, self.idempotency_key, self.step, self.tool,
                self.effect_class, self.status, self.fingerprint, self.at,
                self.finished_at, self.result_sha256)


# --- 39.2 ---------------------------------------------------------------------
@dataclass
class RunState:
    """DURABLE. Everything here is written to the store. Nothing here is
    derivable, and nothing here holds a connection."""
    schema_version: int                         # section 39.6
    run_id: str
    task_id: str
    session_id: str | None
    principal: str

    status: RunStatus                           # section 38.4: the scheduler's view
    machine: S                                  # section 18.2.3: the agent's view
    step: int
    seq: int                                    # last applied event sequence

    goal: str
    plan: TaskGraph | None                      # section 32.3
    artifacts: dict[str, ArtifactRef]           # name -> pointer, not content
    effects: list[EffectRecord]                 # section 24.4.1; LOAD-BEARING
    pinned: PinnedFacts                         # section 27.3.2

    budget_spent: Spend
    resume: Resume | None                       # what it is waiting on
    reclaims: int = 0

    # Carried over from section 18.2.3's machine state, unchanged in meaning.
    pending_calls: list[ToolCall] = field(default_factory=list)
    seen_calls: dict[str, int] = field(default_factory=dict)
    repeats: int = 0
    answer: str | None = None
    note: str | None = None
    started_at: float = 0.0
    suspended_at: float | None = None           # section 39.9 reads this
    snapshot_seq: int = 0                       # section 39.3.2

    # -- not printed ---------------------------------------------------------
    def __post_init__(self) -> None:
        # A migrated snapshot arrives as plain JSON values; coerce the typed ones.
        self.status = RunStatus(self.status)
        self.machine = S(self.machine)
        if isinstance(self.budget_spent, dict):
            self.budget_spent = Spend(**self.budget_spent)
        if isinstance(self.pinned, dict):
            self.pinned = PinnedFacts(**self.pinned)

    @classmethod
    def empty(cls, run_id: str) -> "RunState":
        return cls(schema_version=CURRENT_SCHEMA_VERSION, run_id=run_id, task_id="",
                   session_id=None, principal="", status=RunStatus.CREATED,
                   machine=S.START, step=0, seq=0, goal="", plan=None, artifacts={},
                   effects=[], pinned=PinnedFacts(), budget_spent=Spend(), resume=None)

    @classmethod
    def new(cls, run_id: str, *, goal: str, principal: str, task_id: str | None = None,
            session_id: str | None = None) -> "RunState":
        return replace(cls.empty(run_id), goal=goal, principal=principal,
                       task_id=task_id or run_id, session_id=session_id)


@dataclass
class RunContext:
    """EPHEMERAL. Rebuilt on every resume. Nothing here is written."""
    state: RunState
    messages: list[Message]                     # rebuilt from events
    assembled: AssembledContext | None          # section 30.9
    capability: Capability                      # RE-MINTED, not restored
    lease: Lease                                # this worker's claim (38.4)
    tools: ToolPlane
    gateway: ModelGateway
    policy: PolicyEngine
    trace: Trace

    # -- not printed: the four questions section 18.2.3's step() asks ----------
    @property
    def budget(self) -> Budget:
        lim = self.capability.limits
        return Budget(max_steps=int(lim.get("steps", 20)),
                      max_input_tokens=int(lim.get("input_tokens", 400_000)),
                      max_seconds=float(lim.get("seconds", 300.0)))

    def initial_messages(self, task: str) -> list[Message]:
        return [Message(role="system", content=render_system(self.state)),
                Message(role="user", content=task)]

    def needs_approval(self, call: ToolCall) -> bool:
        return self.policy.check(self.state, Action.tool(call)) is Decision.ASK

    def request_approval(self, run_id: str, calls) -> str:
        return approval_key(run_id, calls)      # pure; the kernel opens it


# --- events ---------------------------------------------------------------------
@dataclass
class Event:
    """One type for both directions. Coming in, it is what _next_event
    produced: a fact about the world, stamped with the time it happened.
    Going out of step_and_emit it also carries `set` and `merge`, the state
    changes that fact caused, and a sequence number. The log stores the
    second form; apply_event reads only that."""
    kind: str
    at: float
    payload: dict[str, Any] = field(default_factory=dict)
    seq: int = 0

    def __getattr__(self, name: str) -> Any:
        # step() was written against attribute access (event.completion).
        if name.startswith("__"):
            raise AttributeError(name)
        try:
            return self.__dict__["payload"][name]
        except KeyError:
            raise AttributeError(name) from None

    @classmethod
    def start(cls, task: str) -> "Event":
        return cls("start", now(), {"task": task})

    @classmethod
    def completion(cls, c: Completion) -> "Event":
        e = cls("completion", now(), {"completion": c})
        e.__dict__["completion"] = c        # the instance value shadows this constructor
        return e

    @classmethod
    def rate_limited(cls, limited: RateLimited) -> "Event":
        """The provider said wait. `billed` is there when what it said
        instead was an answer nobody could use (44.4): that turn did not
        happen, and it was paid for."""
        payload: dict[str, Any] = {"retry_after": limited.retry_after}
        if getattr(limited, "billed", None) is not None:
            payload["billed"] = limited.billed
        return cls("rate_limited", now(), payload)

    @classmethod
    def timer(cls) -> "Event":
        return cls("timer", now())

    @classmethod
    def decision(cls, decision: str) -> "Event":
        assert decision in ("approved", "denied"), decision
        return cls(decision, now())

    @classmethod
    def tool_results(cls, state: RunState, results: list[str]) -> "Event":
        calls = state.pending_calls
        fps: dict[str, int] = {}
        for call, out in zip(calls, results):
            if not out.startswith("REPEAT"):
                fps.setdefault(call_fingerprint(call), state.step)
        return cls("tool_results", now(), {
            "messages": [Message(role="tool", tool_call_id=c.id, content=o)
                         for c, o in zip(calls, results)],
            "fingerprints": fps,
            "repeats_detected": any(o.startswith("REPEAT") for o in results),
            "tools": [c.name for c in calls]})


def now() -> float:
    return CLOCK()


CLOCK: Callable[[], float] = lambda: time.time()   # late-bound, so tests can patch time


# --- blobs: observations by reference (39.3.3) ---------------------------------------
class MemoryBlobs:
    def __init__(self):
        self._d: dict[str, str] = {}

    def put(self, text: str) -> str:
        key = sha256(text.encode()).hexdigest()
        self._d.setdefault(key, text)
        return key

    def get(self, key: str | None) -> str | None:
        return self._d.get(key) if key else None

    def drop(self, key: str) -> None:
        self._d.pop(key, None)


BLOBS: Any = MemoryBlobs()          # store.py installs a durable one


# --- the bridge to Chapter 18 ----------------------------------------------------------
class MachineView:
    """Section 18.2.3's RunState, as a view over the durable state and the
    derived messages. step() reads and writes `state`, `messages`,
    `tokens_in`, `resume_at` and `approval_id`; those live elsewhere now,
    and this maps them. Every other field passes straight through."""

    def __init__(self, rs: RunState, messages: list[Message]):
        object.__setattr__(self, "_rs", rs)
        object.__setattr__(self, "_messages", messages)

    def __getattr__(self, name: str) -> Any:
        rs = self._rs
        if name == "state":
            return rs.machine
        if name == "messages":
            return self._messages
        if name == "tokens_in":
            return rs.budget_spent.input_tokens
        if name == "resume_at":
            return rs.resume.at if rs.resume and rs.resume.kind == "timer" else None
        if name == "approval_id":
            return rs.resume.key if rs.resume and rs.resume.kind == "approval" else None
        return getattr(rs, name)

    def __setattr__(self, name: str, value: Any) -> None:
        rs = self._rs
        if name == "state":
            rs.machine = value
        elif name == "messages":
            self._messages[:] = value               # in place: ctx.messages is this list
        elif name == "tokens_in":
            rs.budget_spent = replace(rs.budget_spent, input_tokens=value)
        elif name == "resume_at":
            rs.resume = Resume.timer(value) if value is not None else None
        elif name == "approval_id":
            rs.resume = Resume.approval(value) if value is not None else None
        else:
            setattr(rs, name, value)


_NOT_RECORDED = {"seq", "effects", "snapshot_seq"}      # each has its own writer


def _changes(before: RunState, after: RunState) -> tuple[dict, dict]:
    """What a transition changed, as (set, merge). A dict that only grew is
    recorded as its new keys, so a long run does not rewrite seen_calls on
    every step (the quadratic of 39.3.4, at small scale)."""
    sets, merges = {}, {}
    for f in dataclasses.fields(RunState):
        if f.name in _NOT_RECORDED:
            continue
        a, b = getattr(before, f.name), getattr(after, f.name)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict) and all(k in b and b[k] == v
                                                               for k, v in a.items()):
            merges[f.name] = {k: v for k, v in b.items() if k not in a}
        else:
            sets[f.name] = b
    return sets, merges


def _account_output(rs: RunState, event: Event) -> None:
    spent = rs.budget_spent
    if event.kind == "completion":
        rs.budget_spent = replace(
            spent, output_tokens=spent.output_tokens + event.completion.output_tokens)
    elif event.kind == "rate_limited" and event.payload.get("billed") is not None:
        rs.budget_spent = spent.plus(event.payload["billed"])      # an unusable answer


def _settle_status(rs: RunState, at: float) -> None:
    """The scheduler's view, derived from the agent's (38.4 from 18.2.3)."""
    if rs.machine is S.ANSWERED:
        rs.status = RunStatus.COMPLETED
    elif rs.machine in TERMINAL:
        rs.status = RunStatus.FAILED
    elif rs.machine in (S.AWAITING_APPROVAL, S.BACKING_OFF):
        if rs.status is not RunStatus.SUSPENDED:
            rs.suspended_at = at
        rs.status = RunStatus.SUSPENDED
    else:
        rs.status = RunStatus.RUNNING
        if rs.suspended_at is not None:
            # Waiting is not running: the time budget counts active time, so
            # the first transition after a pause moves the start forward by
            # the length of the pause (39.9).
            rs.started_at += at - rs.suspended_at
            rs.suspended_at = None
    if rs.status is not RunStatus.SUSPENDED and rs.resume is not None \
            and rs.resume.kind == "human":
        # Whatever a person was asked has been answered: the run moved. A
        # finished run that still says what it is waiting for is the first
        # thing 43.6's invariant check found in this repository.
        rs.resume = None


def _records(event: Event, sets: dict, merges: dict, seq: int) -> list[Event]:
    """The durable form of one transition. Observations go to the blob
    store; the log holds their hashes (39.3.3)."""
    out: list[Event] = []
    payload: dict[str, Any] = {}
    if event.kind == "completion":
        c = event.completion
        payload = {"message": c.message, "input_tokens": c.input_tokens,
                   "output_tokens": c.output_tokens, "stop_reason": c.stop_reason}
    elif event.kind == "tool_results":
        for m, tool in zip(event.messages, event.tools):
            seq += 1
            out.append(Event("tool_result", event.at, {
                "call_id": m.tool_call_id, "tool": tool,
                "sha256": BLOBS.put(m.content or "")}, seq))
        payload = {"repeats_detected": event.repeats_detected}
    elif event.kind == "rate_limited":
        payload = {k: v for k, v in event.payload.items() if k in ("retry_after", "billed")}
    if sets:
        payload["set"] = sets
    if merges:
        payload["merge"] = merges
    out.append(Event(event.kind, event.at, payload, seq + 1))
    return out


# --- 39.7: decide, record, apply ------------------------------------------------------
def step_and_emit(rs: RunState, event: Event,
                  ctx: RunContext) -> tuple[RunState, list[Event]]:
    """Decide with section 18.2.3's step(), record what changed, and build
    the new state from the record alone."""
    scratch = copy.deepcopy(rs)
    step(MachineView(scratch, ctx.messages), event, ctx)     # the same function
    _account_output(scratch, event)                          # step() counts input only
    _settle_status(scratch, event.at)                        # section 38.4's status

    emitted = _records(event, *_changes(rs, scratch), seq=rs.seq)
    new_state = rs
    for e in emitted:
        new_state = apply_event(new_state, e)
    return new_state, emitted


def apply_event(state: RunState, event: Event) -> RunState:
    """The reducer. Live execution and replay both come through here, and
    it consults nothing but the event."""
    new = copy.copy(state)
    for name, value in event.payload.get("set", {}).items():
        setattr(new, name, copy.deepcopy(value))
    for name, added in event.payload.get("merge", {}).items():
        setattr(new, name, {**getattr(new, name), **added})
    new.seq = event.seq
    return new


def new_effects(before: RunState, after: RunState) -> list[EffectRecord]:
    """The ledger rows this transition settled: written once more inside the
    transition's transaction, so the row and the ledger cannot disagree."""
    return [r for r in after.effects if r.step == before.step and r.status != "intent"]


# --- 39.3.1 ---------------------------------------------------------------------------
def effectful_step(ctx: RunContext, call: ToolCall, store) -> str:
    # 1. INTENT. Written before anything touches the world.
    rec = EffectRecord(run_id=ctx.state.run_id, step=ctx.state.step,
                       tool=call.name, fingerprint=call_fingerprint(call),
                       idempotency_key=idempotency_key(ctx.state.run_id, call),
                       effect_class=ctx.tools.effect_class(call.name),
                       status="intent", at=time.time())
    ctx.state.effects.append(rec)
    store.checkpoint(ctx.state, ctx.lease)                   # write 1

    # 2. The effect itself, carrying the idempotency key.
    observation = ctx.tools.execute(call, ctx.capability,
                                    idempotency_key=rec.idempotency_key)

    # 3. OUTCOME, with the observation by reference, so that a batch
    #    interrupted after this point can hand the model the original result.
    rec.status = "ok" if not observation.startswith("ERROR") else "failed"
    rec.result_sha256 = BLOBS.put(observation)
    rec.finished_at = time.time()
    store.checkpoint(ctx.state, ctx.lease)                   # write 2
    return observation


# --- 39.3.2 ---------------------------------------------------------------------------
def load(store, run_id: str) -> RunState:
    raw, from_seq = store.latest_snapshot(run_id)       # (None, 0) if there is none
    state = migrate(raw) if raw else RunState.empty(run_id)     # section 39.6
    for event in store.events_since(run_id, from_seq):
        state = apply_event(state, event)               # the live path's reducer
    state.effects = store.effects(run_id)               # the ledger is a table
    return state


def maybe_snapshot(store, state: RunState, every: int = 25) -> None:
    if state.seq - state.snapshot_seq >= every:
        store.put_snapshot(state)                       # disposable by design


# --- 39.6 -----------------------------------------------------------------------------
class UnmigratableRun(Exception):
    def __init__(self, *, from_version: int):
        super().__init__(f"no migration from schema version {from_version}")
        self.from_version = from_version


MIGRATIONS: dict[int, Callable[[dict], dict]] = {}

def migration(from_version: int):
    def register(fn):
        MIGRATIONS[from_version] = fn
        return fn
    return register


@migration(3)
def _v3_to_v4(raw: dict) -> dict:
    """v4 renamed `state` to `machine` and folded `tokens_in` into `budget_spent`."""
    raw["machine"] = raw.pop("state")
    raw["budget_spent"] = {"input_tokens": raw.pop("tokens_in", 0), "output_tokens": 0}
    raw["schema_version"] = 4
    return raw


def migrate(raw: dict) -> RunState:
    v = raw.get("schema_version", 1)
    while v < CURRENT_SCHEMA_VERSION:
        if v not in MIGRATIONS:
            raise UnmigratableRun(from_version=v)     # loud, not silent
        raw = MIGRATIONS[v](raw)
        v = raw["schema_version"]
    return RunState(**raw)


# --- 39.4 -----------------------------------------------------------------------------
INSTRUCTIONS: dict[str, str] = {"": "You are a careful assistant."}   # by principal


def render_system(state: RunState) -> str:
    """The system prompt is configuration, re-derived on every resume."""
    return INSTRUCTIONS.get(state.principal, INSTRUCTIONS[""])


def recompact(msgs: list[Message], upto_seq: int, pinned: PinnedFacts) -> list[Message]:
    """Re-render a compaction from the pinned block (39.1's last row). The
    compactor itself is section 27.3; this keeps the head, the pinned
    facts, and the most recent four messages."""
    head, tail = msgs[:2], msgs[2:][-4:]
    block = "\n".join(["[earlier steps compacted]"] + pinned.identifiers
                      + pinned.decisions + pinned.commitments + pinned.open_errors)
    return head + [Message(role="user", content=block)] + tail


def resume(store, run_id: str, worker_id: str, deps: Deps) -> RunContext:
    state = load(store, run_id)                          # sections 39.3.2, 39.6
    lease = store.lease_for(run_id, worker_id)           # LeaseLost if not ours

    # Everything below this line is REBUILT, not restored.
    messages = rebuild_messages(store.events(run_id), state)
    capability = deps.policy.mint(state.principal, state.run_id,
                                  ttl_s=LEASE_TTL)       # re-minted
    ctx = RunContext(state=state, messages=messages, assembled=None,
                     capability=capability, lease=lease, tools=deps.tools,
                     gateway=deps.gateway, policy=deps.policy,
                     trace=Trace(run_id=run_id))

    # Then reconcile with a world that has moved. Sections below.
    reconcile_effects(ctx, store)
    reconcile_world(ctx, deps)
    return ctx


def rebuild_messages(events: Iterable[Event], state: RunState) -> list[Message]:
    """The message list is DERIVED. Two properties matter: it is a pure
    function of the events, and observations are fetched by reference."""
    msgs = [Message(role="system", content=render_system(state)),
            Message(role="user", content=state.goal)]
    for e in events:
        match e.kind:
            case "completion":
                msgs.append(e.payload["message"])
            case "tool_result":
                # The event holds a hash, not the text. Fetch it, or, if the
                # blob has been garbage-collected, say so rather than
                # silently producing a shorter history.
                body = BLOBS.get(e.payload["sha256"])
                if body is None:
                    body = f"[observation {e.payload['sha256'][:8]} no longer available]"
                msgs.append(Message(role="tool", tool_call_id=e.payload["call_id"],
                                    content=body))
            case "compaction":
                # Re-render rather than restoring: section 39.1's last row.
                msgs = recompact(msgs, e.payload["upto_seq"], state.pinned)
            case "fact_changed":
                msgs.append(Message(role="user", content=e.payload["note"]))
    return msgs


def reconcile_effects(ctx: RunContext, store) -> None:
    for rec in ctx.state.effects:
        if rec.status in ("ok", "failed"):
            continue                          # settled; nothing to do

        # status == 'intent': we wrote the intent and then stopped. The
        # effect MAY have happened. This is section 24.1's AMBIGUOUS class,
        # persisted across a crash.
        cls = rec.effect_class
        if cls == Effect.READ:
            rec.status = "failed"             # harmless; it will be redone
        elif ctx.tools.has_verify(rec.tool):
            outcome = ctx.tools.verify(rec)   # ask the far side
            rec.status = "ok" if outcome.found else "failed"
        elif ctx.tools.is_idempotent(rec.tool):
            rec.status = "unknown"            # safe to retry with the key
        else:
            # Destructive, no verify, not idempotent. Nothing can decide
            # this. It does not get guessed.
            ctx.state.status = RunStatus.SUSPENDED
            ctx.state.resume = Resume.human(
                reason=f"unresolved effect: {rec.tool} at step {rec.step} "
                       f"may or may not have completed")
            return
    store.checkpoint(ctx.state, ctx.lease)


def render_changes(ctx: RunContext) -> str:
    paused = time.time() - (ctx.state.suspended_at or time.time())
    lines = [f"You have been paused for {paused / 3600:.1f} hours. "
             "The following facts have changed since you last saw them:"]
    lines += [f"- {c}" for c in ctx.state.pinned.changes]
    ctx.state.pinned.changes = []
    return "\n".join(lines)


def reconcile_world(ctx: RunContext, deps: Deps) -> None:
    if ctx.state.suspended_at is None:
        return                              # reclaimed after a crash, not paused
    paused_for = time.time() - ctx.state.suspended_at
    stale = [f for f in ctx.state.pinned.facts
             if paused_for > VOLATILITY[f.kind]]         # per-kind half-lives
    if not stale:
        return
    for fact in stale:
        current = deps.tools.refetch(fact)
        if current is None:
            ctx.state.pinned.mark_gone(fact)
        elif current != fact.value:
            ctx.state.pinned.replace(fact, current)
            ctx.trace.note("stale_fact_updated", fact=fact.name,
                           was=fact.value, now=current)
    if not ctx.state.pinned.changes:
        return                              # looked, and nothing had moved
    # The agent must be TOLD, not silently corrected. A model that resumes
    # with different facts and no explanation will contradict its own
    # earlier reasoning without noticing.
    note = render_changes(ctx)
    ctx.messages.append(Message(role="user", content=note))
    # And told durably. The note and the corrected facts are an event, or
    # the next resume rebuilds a history in which neither ever happened.
    deps.store.fact_changed(ctx.state, ctx.lease, note)


# --- 39.9 -----------------------------------------------------------------------------
def still_wanted(ctx: RunContext, deps) -> bool:
    if ctx.state.suspended_at is None:
        return True                         # it was never paused
    paused_for = time.time() - ctx.state.suspended_at
    if paused_for < deps.cfg.confirm_after_s:
        return True
    if ctx.state.session_id and deps.sessions.is_active(ctx.state.session_id):
        return True
    return deps.tasks.is_still_open(ctx.state.task_id)   # the record of record


# --- 39.8: the kill switch -------------------------------------------------------------
KILL_POINTS = [
    "before_intent_checkpoint",
    "after_intent_before_effect",      # the dangerous one
    "after_effect_before_outcome",     # the other dangerous one
    "after_outcome_before_transition",
    "after_transition_before_commit",
    "mid_commit",                      # needs a DB-level fault injector
    "after_commit_before_lease_renew",
]


class SimulatedCrash(BaseException):
    """BaseException on purpose: it must slip past every handler that would
    tidy up, exactly as SIGKILL does."""


_KILL: contextvars.ContextVar = contextvars.ContextVar("kill", default=None)


@contextmanager
def kill_at(point: str, step: int):
    """Raise a synthetic fatal error at a named boundary. The kernel must
    treat it exactly as it would a SIGKILL: no cleanup, no finally block
    that writes anything."""
    token = _KILL.set((point, step))
    try:
        yield
    except SimulatedCrash:
        pass                      # expected; the run is now mid-flight
    finally:
        _KILL.reset(token)


def checkpoint_hook(point: str, step: int) -> None:
    """Called at every boundary in KILL_POINTS. A no-op in production."""
    armed = _KILL.get()
    if armed == (point, step):
        raise SimulatedCrash(point, step)


# --- policy vocabulary (38.5; Chapter 65 builds the engine) --------------------------
class Decision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


@dataclass(frozen=True)
class Action:
    kind: str
    call: ToolCall | None = None

    @classmethod
    def tool(cls, call: ToolCall) -> "Action":
        return cls("tool", call)


def denied_observation(call: ToolCall) -> str:
    return (f"ERROR {call.name} was not permitted\nCAUSE policy denied this call\n"
            f"NEXT  do not retry it; continue without it or report that it was refused")


def repeat_observation(call: ToolCall, rs: RunState) -> str:
    first = rs.seen_calls[call_fingerprint(call)]
    return (f"REPEAT: you already called {call.name} with these exact arguments at "
            f"step {first} and got the result above. Try something different, or "
            f"stop and report what you found.")


# --- the model side (38.5's ModelGateway; Chapter 97 in full) ---------------------------
@dataclass
class Request:
    messages: list[Message]
    tools: list[dict]
    effort: str = "medium"


class Gateway:
    """The smallest ModelGateway: one model, through Chapter 9's complete()."""

    def __init__(self, model: str):
        self.model = model

    def complete(self, req: Request, cap: Capability) -> Completion:
        return complete(model=self.model, messages=req.messages, tools=req.tools)


def effort_for(rs: RunState, purpose: str) -> str:
    """Section 36.5 chooses per step; a constant here."""
    return "medium"


ASSEMBLER = make_assembler()


class UnreachableMachineState(Exception):
    pass


# --- 39.7: the kernel -------------------------------------------------------------------
class DurableKernel:
    """Advances one run by one transition, durably. About 380 lines in the
    companion repository with its reducer and reconciliation; the structure
    is here."""

    def __init__(self, store: StateStore, tools: ToolPlane,
                 gateway: ModelGateway, policy: PolicyEngine, cfg):
        self.store, self.tools, self.gateway = store, tools, gateway
        self.policy, self.cfg = policy, cfg

    def advance(self, ctx: RunContext) -> RunContext:
        rs = ctx.state
        event = self._next_event(ctx)

        # The transition itself is pure: section 18.2.2's replay property.
        new_state, emitted = step_and_emit(rs, event, ctx)

        # One transaction: events, run row, and any effect records together.
        # Partial application of a transition is the one thing that would
        # make replay unsound.
        with self.store.transaction() as tx:
            tx.append_events(rs.run_id, emitted)
            tx.update_run_row(new_state, expected_seq=rs.seq, lease=ctx.lease)
            for rec in new_effects(rs, new_state):
                tx.upsert_effect(rec)                   # the dedup constraint
        ctx.state = new_state
        maybe_snapshot(self.store, new_state, every=self.cfg.snapshot_every)
        return ctx

    def _next_event(self, ctx: RunContext) -> Event:
        """Produce the event the machine is waiting for. This is where all
        the nondeterminism and all the I/O live."""
        rs = ctx.state
        match rs.machine:
            case S.START:
                return Event.start(rs.goal)

            case S.AWAITING_MODEL:
                ctx.assembled = ASSEMBLER.assemble(
                    MachineView(rs, ctx.messages), window=self.cfg.window)  # 30.9
                try:
                    completion = self.gateway.complete(
                        Request(messages=ctx.assembled.messages,
                                tools=self.tools.definitions(ctx.capability),
                                effort=effort_for(rs, "step")),   # section 36.5
                        ctx.capability)
                except RateLimited as exc:
                    return Event.rate_limited(exc)
                return Event.completion(completion)

            case S.EXECUTING_TOOLS:
                # Approval was settled before this state was entered: step()
                # asked ctx.needs_approval for the whole batch (18.2.3).
                results = []
                for call in rs.pending_calls:
                    if call_fingerprint(call) in rs.seen_calls:   # section 11.6.2
                        results.append(repeat_observation(call, rs))
                        continue
                    decision = self.policy.check(rs, Action.tool(call))
                    if decision is Decision.DENY:
                        results.append(denied_observation(call))
                        continue
                    results.append(self._effectful(ctx, call))  # section 39.3.1
                return Event.tool_results(rs, results)

            case S.BACKING_OFF:
                return Event.timer()

            case S.AWAITING_APPROVAL:
                # The scheduler does not claim a suspended run until its
                # trigger has fired, so there is a decision to read.
                return Event.decision(self.policy.decision(rs.resume.key))

        raise UnreachableMachineState(rs.machine)

    # -- not printed ---------------------------------------------------------
    def _effectful(self, ctx: RunContext, call: ToolCall) -> str:
        """Run one call, consulting the ledger first. This is where a
        resumed batch avoids repeating what it already did."""
        if self.tools.effect_class(call.name) == Effect.READ:
            return self.tools.execute(call, ctx.capability)   # no intent needed
        rec = _ledger_entry(ctx.state, call)
        if rec is None:
            return effectful_step(ctx, call, self.store)
        if rec.result_sha256:
            # Settled, with its outcome recorded: hand back the original.
            body = BLOBS.get(rec.result_sha256)
            return body if body is not None else _unrecorded(rec)
        if rec.status == "ok":
            # Verified done by the far side, but the crash took the output.
            return rec.summary or _unrecorded(rec)
        if rec.status in ("failed", "unknown"):
            # Reconciled: it did not happen, or it is safe to repeat under
            # the SAME key, read from the record and never recomputed.
            return self._retry(ctx, call, rec)
        raise UnresolvedEffect(rec.tool, rec.step)

    def _retry(self, ctx: RunContext, call: ToolCall, rec: EffectRecord) -> str:
        rec.status, rec.at = "intent", time.time()
        self.store.checkpoint(ctx.state, ctx.lease)
        observation = self.tools.execute(call, ctx.capability,
                                         idempotency_key=rec.idempotency_key)
        rec.status = "ok" if not observation.startswith("ERROR") else "failed"
        rec.result_sha256 = BLOBS.put(observation)
        rec.finished_at = time.time()
        self.store.checkpoint(ctx.state, ctx.lease)
        return observation

    def after_commit(self, ctx: RunContext) -> None:
        """Effects of the transition that are safe only once it is durable:
        opening the approval request the machine is now waiting on."""
        rs = ctx.state
        if rs.machine is S.AWAITING_APPROVAL and rs.resume and rs.resume.kind == "approval":
            self.policy.open_approval(rs.resume.key, rs.run_id, rs.pending_calls)


class UnresolvedEffect(Exception):
    def __init__(self, tool: str, step: int):
        super().__init__(f"{tool} at step {step} is still an intent; reconcile first")


def _unrecorded(rec: EffectRecord) -> str:
    return (f"{rec.tool} completed at step {rec.step} before an interruption. Its "
            f"output was not captured. Do not repeat it; read the current state "
            f"if you need the result.")


def _ledger_entry(state: RunState, call: ToolCall) -> EffectRecord | None:
    """The record for this call in the current step: the n-th record with
    this fingerprint for the n-th such call in the batch. Not looked up by
    a recomputed key (39.8's second defect)."""
    fp = call_fingerprint(call)
    same = [c for c in state.pending_calls if call_fingerprint(c) == fp]
    nth = next((i for i, c in enumerate(same) if c.id == call.id), 0)
    recs = [r for r in state.effects if r.step == state.step and r.fingerprint == fp]
    return recs[nth] if nth < len(recs) else None


# --- tools with declared effects (the part of the tool plane 39 needs) ------------------
@dataclass
class Outcome:
    found: bool
    detail: str = ""


class ToolPlane:
    """Chapter 11's registry, plus what resumption needs to know about each
    tool: its effect class, whether the far side deduplicates on a key,
    and how to ask the far side whether something happened."""

    def __init__(self, registry: ToolRegistry, effects: dict[str, Effect] | None = None,
                 verifiers: dict[str, Callable[[EffectRecord], Outcome]] | None = None,
                 refetchers: dict[str, Callable[[Fact], Any]] | None = None,
                 versions: dict[str, str] | None = None,
                 resources: dict[str, Callable[[dict], set]] | None = None,
                 deadlines: dict[str, float] | None = None,
                 uncancellable: dict[str, float] | None = None):
        self.registry = registry
        self.effects = effects or {}
        self.verifiers = verifiers or {}
        self.refetchers = refetchers or {}
        self.versions = versions or {}
        self.resources = resources or {}        # name -> arguments -> what it touches
        self.deadlines = deadlines or {}        # name -> the tool's own timeout, seconds
        self.uncancellable = uncancellable or {}    # name -> the longest it can take

    def _effect(self, name: str) -> Effect:
        return self.effects.get(name, Effect(Effect.DESTRUCTIVE))

    def definitions(self, cap: Capability) -> list[dict]:
        return [d for d in self.registry.definitions() if d["name"] in cap.tools]

    def invalid(self, call: ToolCall) -> str | None:
        """Section 44.3: the schema the model was shown is the validator. A
        call that breaks it is answered here and never reaches the handler,
        so a handler can rely on what its schema says."""
        if call.name not in self.registry:
            return None                         # the registry says so itself
        wrong = violations(self.registry[call.name].schema, call.arguments)
        if not wrong:
            return None
        return (f"ERROR {call.name} was not called\nCAUSE {'; '.join(wrong)}\n"
                f"NEXT  call it again with arguments that match its schema")

    def execute(self, call: ToolCall, cap: Capability, *,
                idempotency_key: str | None = None) -> str:
        if call.name not in cap.tools:
            return (f"ERROR {call.name} is not available to this run\n"
                    f"CAUSE the capability does not include it\nNEXT  use another tool")
        if (refused := self.invalid(call)) is not None:
            return refused
        if idempotency_key is not None:
            call = ToolCall(call.id, call.name,
                            {**call.arguments, "idempotency_key": idempotency_key})
        return self.registry.execute(call)

    def effect_class(self, name: str) -> str:
        return self._effect(name).klass

    def requires_approval(self, name: str) -> bool:
        return self._effect(name).requires_approval

    def is_idempotent(self, name: str) -> bool:
        return self._effect(name).idempotent_with_key

    def has_verify(self, name: str) -> bool:
        return name in self.verifiers

    # -- what Chapter 41 asks of a tool ------------------------------------------
    def resources_touched(self, call: ToolCall):
        """The identifiers this call will read or write (a path, a ticket,
        an account), or UNKNOWN if the tool has not said."""
        fn = self.resources.get(call.name)
        return set(fn(call.arguments)) if fn else UNKNOWN

    def deadline(self, call: ToolCall) -> float | None:
        return self.deadlines.get(call.name)

    def cancellable(self, name: str) -> bool:
        return name not in self.uncancellable

    def max_duration_s(self, name: str) -> float:
        return self.uncancellable.get(name, 0.0)

    def version(self, name: str) -> str:
        """What changes when the tool's behaviour does: its own version and,
        for a tool that calls a model, that model's identity (40.6.1)."""
        return self.versions.get(name, "1")

    def verify(self, rec: EffectRecord) -> Outcome:
        return self.verifiers[rec.tool](rec)

    def refetch(self, fact: Fact) -> Any:
        fn = self.refetchers.get(fact.kind)
        return fn(fact) if fn else fact.value


# --- a policy engine small enough to read (Chapter 65 replaces it) ----------------------
class SimplePolicy:
    """Allow by default; deny what is listed; ask for whatever the tool
    declares needs approval, until that batch has been approved."""

    def __init__(self, tools: ToolPlane, *, deny: frozenset[str] = frozenset(),
                 limits: dict[str, Limit] | None = None, on_decision=None):
        self.tools, self.deny = tools, deny
        self.limits = limits or {}
        self.approvals: dict[str, str] = {}          # key -> pending|approved|denied
        self.on_decision = on_decision               # store.fire, to wake the run

    def mint(self, principal: str, run_id: str, *, ttl_s: float) -> Capability:
        allowed = frozenset(d["name"] for d in self.tools.registry.definitions()) - self.deny
        return Capability(run_id=run_id, principal=principal, tools=allowed,
                          resources=frozenset(), limits=dict(self.limits),
                          expires_at=time.time() + ttl_s)

    def check(self, run: RunState, action: Action) -> Decision:
        name = action.call.name
        if name in self.deny:
            return Decision.DENY
        if self.tools.requires_approval(name):
            batch = approval_key(run.run_id, run.pending_calls or [action.call])
            if self.approvals.get(batch) != "approved":
                return Decision.ASK
        return Decision.ALLOW

    def open_approval(self, key: str, run_id: str, calls) -> None:
        self.approvals.setdefault(key, "pending")    # idempotent by key

    def decide(self, key: str, approved: bool) -> None:
        self.approvals[key] = "approved" if approved else "denied"
        if self.on_decision:
            self.on_decision(key)

    def decision(self, key: str) -> str:
        return self.approvals[key]


# --- wiring -------------------------------------------------------------------------------
@dataclass
class Config:
    snapshot_every: int = 25
    window: int = 128_000
    confirm_after_s: float = 6 * 3600.0
    lease_ttl_s: float = LEASE_TTL
    parallel_tools: bool = False            # Chapter 41's ParallelKernel
    step_deadline_s: float | None = None    # a deadline for one step's tool calls
    reliability: Any = None                 # Chapter 43's Reliability, when wrapped


@dataclass
class Deps:
    store: Any
    tools: ToolPlane
    gateway: Any
    policy: Any
    cfg: Config = field(default_factory=Config)
    sessions: Any = None
    tasks: Any = None

    @property
    def kernel(self) -> DurableKernel:
        if self.cfg.parallel_tools:                 # Chapter 41: waves within a step
            from concurrency import ParallelKernel
            kernel = ParallelKernel(self.store, self.tools, self.gateway, self.policy, self.cfg)
        else:
            kernel = DurableKernel(self.store, self.tools, self.gateway, self.policy, self.cfg)
        if self.cfg.reliability is not None:        # Chapter 43: the step boundary
            from reliability import ReliableKernel
            return ReliableKernel(kernel, self.cfg.reliability)
        return kernel


def work(deps: Deps, worker_id: str, run_id: str | None = None, max_transitions: int = 10_000,
         scheduler=None):
    """Section 38.5's worker loop, for one claim: claim, resume, advance one
    transition at a time, renew between transitions, stop when the run is
    no longer RUNNING or, given a scheduler, when it says to yield (40.4).
    Returns the final RunState, or None if nothing was claimable."""
    claimed = deps.store.claim_next(worker_id, ttl_s=deps.cfg.lease_ttl_s, run_id=run_id)
    if claimed is None:
        return None
    ctx = resume(deps.store, claimed, worker_id, deps)
    kernel = deps.kernel
    if scheduler is not None:
        from scheduler import Claim
        claim = Claim(claimed, priority=deps.store.row(claimed)["priority"])
    if ctx.state.status is RunStatus.SUSPENDED:          # reconcile parked it
        deps.store.park(ctx.state, ctx.lease)
        return ctx.state
    for _ in range(max_transitions):
        if ctx.state.status is not RunStatus.RUNNING:
            break
        try:
            if reason := deps.store.cancel_requested(claimed):   # between transitions
                raise Cancelled(reason)
            ctx = kernel.advance(ctx)                    # exactly one transition
        except Cancelled as stop:
            # A status, not an absence (41.4.2): the reason, the step it
            # reached, and the ledger as it stands.
            return deps.store.cancel_run(ctx.state, ctx.lease, str(stop))
        kernel.after_commit(ctx)
        if ctx.state.status is RunStatus.RUNNING:
            ctx.lease = deps.store.renew(ctx.lease, ttl_s=deps.cfg.lease_ttl_s)
            if scheduler is not None:
                claim.steps += 1
                if scheduler.should_yield(claim) and \
                        deps.store.yield_run(claimed, worker_id):   # fairness, 40.4
                    return load(deps.store, claimed)
    return ctx.state
