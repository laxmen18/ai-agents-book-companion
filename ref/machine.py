"""machine.py: the agent as an explicit state machine.

Section 39.7 makes this durable by adding a checkpoint store and a resume
path. Nothing in the state or transition definitions changes there.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class S(str, Enum):
    START = "start"
    AWAITING_MODEL = "awaiting_model"
    EXECUTING_TOOLS = "executing_tools"
    AWAITING_APPROVAL = "awaiting_approval"
    BACKING_OFF = "backing_off"
    ANSWERED = "answered"
    BUDGET_EXHAUSTED = "budget_exhausted"
    FAILED = "failed"


TERMINAL = {S.ANSWERED, S.BUDGET_EXHAUSTED, S.FAILED}
SUSPENDABLE = {S.AWAITING_APPROVAL, S.BACKING_OFF, S.AWAITING_MODEL}


@dataclass
class RunState:
    """Everything needed to resume. If it is not in here, it is not durable."""
    run_id: str
    state: S = S.START
    step: int = 0
    messages: list = field(default_factory=list)
    pending_calls: list = field(default_factory=list)
    seen_calls: dict[str, int] = field(default_factory=dict)
    repeats: int = 0
    tokens_in: int = 0
    started_at: float = 0.0                 # from the start event, not a clock
    resume_at: float | None = None          # BACKING_OFF wakes here
    approval_id: str | None = None          # AWAITING_APPROVAL waits on this
    answer: str | None = None
    note: str | None = None                 # why the last transition happened


# --- Not printed: the event type and two helpers step() uses. -------------
@dataclass
class Event:
    """A fact about something that happened (section 18.4.2), never a command."""
    kind: str
    at: float                                # when it happened; step() reads no clock
    task: str | None = None                  # start
    completion: Any = None                   # completion
    retry_after: float = 0.0                 # rate_limited
    messages: list = field(default_factory=list)          # tool_results
    fingerprints: dict[str, int] = field(default_factory=dict)
    repeats_detected: bool = False


class UnhandledTransition(Exception):
    def __init__(self, state: S, kind: str):
        super().__init__(f"no transition from {state.value!r} on {kind!r}")
        self.state, self.kind = state, kind


def _to(rs: RunState, state: S, note: str | None = None) -> RunState:
    rs.state, rs.note = state, note
    return rs


def step(rs: RunState, event: "Event", ctx) -> RunState:
    """Pure with respect to the world: every effect goes through ctx."""
    match (rs.state, event.kind):

        case (S.START, "start"):
            rs.started_at = event.at
            rs.messages = ctx.initial_messages(event.task)
            return _to(rs, S.AWAITING_MODEL)

        case (S.AWAITING_MODEL, "completion"):
            rs.step += 1
            rs.tokens_in += event.completion.input_tokens
            rs.messages.append(event.completion.message)
            calls = event.completion.message.tool_calls
            if not calls:                    # an answer on the last step counts
                rs.answer = event.completion.message.content
                return _to(rs, S.ANSWERED)
            over = ctx.budget.exceeded(steps=rs.step,
                                       input_tokens=rs.tokens_in,
                                       elapsed=event.at - rs.started_at)
            if over:
                return _to(rs, S.BUDGET_EXHAUSTED, note=over)
            rs.pending_calls = calls
            if any(ctx.needs_approval(c) for c in calls):
                rs.approval_id = ctx.request_approval(rs.run_id, calls)
                return _to(rs, S.AWAITING_APPROVAL)
            return _to(rs, S.EXECUTING_TOOLS)

        case (S.AWAITING_MODEL, "rate_limited"):
            rs.resume_at = event.at + event.retry_after
            return _to(rs, S.BACKING_OFF)

        case (S.BACKING_OFF, "timer"):
            rs.resume_at = None
            return _to(rs, S.AWAITING_MODEL)

        case (S.AWAITING_APPROVAL, "approved"):
            rs.approval_id = None
            return _to(rs, S.EXECUTING_TOOLS)

        case (S.AWAITING_APPROVAL, "denied"):
            rs.approval_id = None
            return _to(rs, S.FAILED, note="approval denied")

        case (S.EXECUTING_TOOLS, "tool_results"):
            rs.messages.extend(event.messages)
            rs.seen_calls.update(event.fingerprints)   # section 11.6.2
            rs.pending_calls = []
            if event.repeats_detected:
                rs.repeats += 1
                if rs.repeats >= 3:
                    return _to(rs, S.FAILED, note="loop")
            return _to(rs, S.AWAITING_MODEL)

    raise UnhandledTransition(rs.state, event.kind)


def drive(rs: RunState, ctx) -> RunState:
    while rs.state not in TERMINAL:
        event = ctx.next_event(rs)      # calls the model, runs tools, waits
        rs = step(rs, event, ctx)
        ctx.checkpoint(rs)              # a no-op in this chapter; Chapter 39
        if rs.state in SUSPENDABLE and ctx.should_suspend(rs):
            return rs                   # release the process; resume later
    return rs


def rebuild(run_id: str, events: list[Event], ctx) -> RunState:
    rs = RunState(run_id=run_id)
    for e in events:
        rs = step(rs, e, ctx.replay_mode())
    return rs


# ---------------------------------------------------------------------------
# Not printed in Chapter 18: the context that step() and drive() talk to.
# Everything with an effect or a clock lives here, which is why step() can be
# replayed. Chapter 39 replaces checkpoint() with a durable store.
# ---------------------------------------------------------------------------
import hashlib
import time

from model import Message, complete
from agent import Budget, call_fingerprint


class RateLimited(Exception):
    """Raised by a transport when the provider asks us to wait."""
    def __init__(self, retry_after: float):
        super().__init__(f"rate limited; retry after {retry_after}s")
        self.retry_after = retry_after


class NotReady(Exception):
    """drive() was called on a suspended run whose trigger has not fired."""


def approval_key(run_id: str, calls) -> str:
    """Deterministic, so asking twice returns the same approval and replay
    reproduces the id without asking anyone."""
    fps = ",".join(call_fingerprint(c) for c in calls)
    return hashlib.sha256(f"{run_id}|{fps}".encode()).hexdigest()[:16]


class LocalContext:
    def __init__(self, *, task: str, instructions: str, registry, model: str,
                 budget: Budget | None = None,
                 approval_required: frozenset[str] = frozenset(),
                 suspend_backoff_over: float = 1.0,
                 clock=time.time, sleep=time.sleep, max_repeats: int = 3,
                 assembler=None, window: int = 128_000):
        self.task, self.instructions = task, instructions
        self.registry, self.model = registry, model
        self.budget = budget or Budget()
        self.approval_required = approval_required
        self.suspend_backoff_over = suspend_backoff_over
        self.clock, self.sleep = clock, sleep
        self.approvals: dict[str, str] = {}      # id -> pending|approved|denied
        self.log: list[Event] = []               # every event, in order
        self.checkpoints: list[S] = []
        self.assembler, self.window = assembler, window      # Chapter 30
        self.last_context = None

    # -- read by step() ----------------------------------------------------
    def initial_messages(self, task: str) -> list[Message]:
        return [Message(role="system", content=self.instructions),
                Message(role="user", content=task)]

    def needs_approval(self, call) -> bool:
        return call.name in self.approval_required

    def request_approval(self, run_id: str, calls) -> str:
        key = approval_key(run_id, calls)
        self.approvals.setdefault(key, "pending")
        return key

    # -- used by drive() ---------------------------------------------------
    def next_event(self, rs: RunState) -> Event:
        event = self._produce(rs)
        self.log.append(event)
        return event

    def _produce(self, rs: RunState) -> Event:
        now = self.clock()
        if rs.state is S.START:
            return Event("start", at=now, task=self.task)
        if rs.state is S.AWAITING_MODEL:
            messages = rs.messages                 # Chapter 18: the whole record
            if self.assembler is not None:         # Chapter 30: a view of it
                assembled = self.assembler.assemble(rs, window=self.window)
                self.last_context = assembled      # the trace reads it (30.9.3)
                messages = assembled.messages
            try:
                c = complete(model=self.model, messages=messages,
                             tools=self.registry.definitions())
            except RateLimited as exc:
                return Event("rate_limited", at=self.clock(), retry_after=exc.retry_after)
            return Event("completion", at=self.clock(), completion=c)
        if rs.state is S.EXECUTING_TOOLS:
            msgs, fps, repeated = [], {}, False
            for call in rs.pending_calls:
                fp = call_fingerprint(call)
                if fp in rs.seen_calls or fp in fps:
                    repeated = True
                    first = rs.seen_calls.get(fp, fps.get(fp))
                    out = (f"REPEAT: you already called {call.name} with these exact "
                           f"arguments at step {first} and got the result above. "
                           f"Try something different, or stop and report what you found.")
                else:
                    fps[fp] = rs.step
                    out = self.registry.execute(call)
                msgs.append(Message(role="tool", tool_call_id=call.id, content=out))
            return Event("tool_results", at=self.clock(), messages=msgs,
                         fingerprints=fps, repeats_detected=repeated)
        if rs.state is S.AWAITING_APPROVAL:
            decision = self.approvals.get(rs.approval_id, "pending")
            if decision == "pending":
                raise NotReady(rs.approval_id)
            return Event(decision, at=now)
        if rs.state is S.BACKING_OFF:
            wait = (rs.resume_at or now) - now
            if wait > 0:
                self.sleep(wait)
            return Event("timer", at=self.clock())
        raise NotReady(rs.state)

    def checkpoint(self, rs: RunState) -> None:
        self.checkpoints.append(rs.state)          # a no-op in Chapter 18

    def should_suspend(self, rs: RunState) -> bool:
        if rs.state is S.AWAITING_APPROVAL:
            return self.approvals.get(rs.approval_id) == "pending"
        if rs.state is S.BACKING_OFF:
            return (rs.resume_at or 0) - self.clock() > self.suspend_backoff_over
        return False

    def decide(self, approval_id: str, approved: bool) -> None:
        """What the approval service calls. Then drive() the run again."""
        self.approvals[approval_id] = "approved" if approved else "denied"

    def replay_mode(self) -> "ReplayContext":
        return ReplayContext(self)


class ReplayContext:
    """What rebuild() uses. Same answers to the questions step() asks, and
    no effects: request_approval() computes the id and records nothing."""

    def __init__(self, live: LocalContext):
        self.budget = live.budget
        self._live = live

    def initial_messages(self, task: str) -> list[Message]:
        return self._live.initial_messages(task)

    def needs_approval(self, call) -> bool:
        return self._live.needs_approval(call)

    def request_approval(self, run_id: str, calls) -> str:
        return approval_key(run_id, calls)

    def replay_mode(self) -> "ReplayContext":
        return self


def start(run_id: str) -> RunState:
    return RunState(run_id=run_id)
