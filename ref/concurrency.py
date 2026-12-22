"""concurrency.py: what runs together, what happens when part of it fails,
and what cancellation is allowed to promise. Chapter 41.

Python 3.11 or later: this file uses asyncio.TaskGroup and `except*`.

The book prints independent, waves, run_wave, execute_one, CancelScope,
execute_effectful, Branch, merge, may_speculate and execute_step. The rest
is what they call, and ParallelKernel, which puts the step executor under
Chapter 39's kernel so that the reads of one model turn run together and
every write still goes through the effect ledger, one at a time.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from agent import call_fingerprint
from durable import (UNKNOWN, Action, Cancelled, Decision, DurableKernel, Effect,
                     EffectRecord, Event, RunContext, SimulatedCrash, ToolPlane,
                     _ledger_entry, denied_observation, idempotency_key, repeat_observation)
import durable
from machine import S
from model import Message, ToolCall
from plan import REF, _strings


# ---------------------------------------------------------------------------
# 41.2: what may run together
# ---------------------------------------------------------------------------

def references(arguments: dict, call_id: str) -> bool:
    """Does one call's arguments name another call's result (`${id.field}`,
    section 15.2.4)?"""
    return any(m[0] == call_id for text in _strings(arguments) for m in REF.findall(text))


def is_read(call: ToolCall, tools) -> bool:
    return tools.effect_class(call.name) == Effect.READ


def independent(a: ToolCall, b: ToolCall, tools: ToolPlane) -> bool:
    """Conservative. A false negative costs latency; a false positive
    corrupts something."""
    if references(b.arguments, a.id) or references(a.arguments, b.id):
        return False                                   # dataflow, section 15.2.4
    if is_read(a, tools) and is_read(b, tools):
        return True                                    # always safe
    ra, rb = tools.resources_touched(a), tools.resources_touched(b)
    if ra is UNKNOWN or rb is UNKNOWN:
        return False                                   # unannotated tool: serialize
    return ra.isdisjoint(rb)


def waves(calls: list[ToolCall], tools: ToolPlane) -> list[list[ToolCall]]:
    remaining, out = list(calls), []
    while remaining:
        wave, held = [remaining[0]], []
        for c in remaining[1:]:
            # c may run now only if nothing it conflicts with is running
            # now OR HELD: a call that waits keeps everything that
            # conflicts with it waiting behind it, in the order emitted.
            if all(independent(c, x, tools) for x in wave + held) \
                    and all(is_read(x, tools) for x in wave + [c]):   # 41.2.3
                wave.append(c)
            else:
                held.append(c)
        out.append(wave)
        remaining = held
    return out


class WavePolicy(Enum):
    ALL_OR_NOTHING = "all_or_nothing"   # one failure cancels the rest; the error only
    BEST_EFFORT = "best_effort"         # the rest finish; successes and the error


def policy_for(wave: list[ToolCall], tools) -> WavePolicy:
    """A wave is all reads or one write (41.2.3). Reads are gathered; a
    read set a tool plane declares transactional is all or nothing."""
    names = {c.name for c in wave}
    if getattr(tools, "transactional", None) and names & set(tools.transactional):
        return WavePolicy.ALL_OR_NOTHING
    return WavePolicy.BEST_EFFORT


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    content: str
    status: str = "ok"                  # ok | failed | skipped

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @classmethod
    def of(cls, call: ToolCall, observation: str) -> "ToolResult":
        return cls(call, observation, "failed" if observation.startswith("ERROR") else "ok")

    @classmethod
    def failed(cls, call: ToolCall, why) -> "ToolResult":
        text = str(why)
        return cls(call, text if text.startswith("ERROR") else
                   f"ERROR {call.name} failed\nCAUSE {text}\nNEXT  decide whether to retry",
                   "failed")

    @classmethod
    def skipped(cls, call: ToolCall, why: str) -> "ToolResult":
        return cls(call, f"ERROR {call.name} was not run\nCAUSE {why}\n"
                         f"NEXT  call it again if it is still wanted", "skipped")

    def as_message(self) -> Message:
        return Message(role="tool", tool_call_id=self.call.id, content=self.content)


class WaveFailed(Exception):
    def __init__(self, result: ToolResult):
        super().__init__(result.content.splitlines()[0])
        self.result = result


# ---------------------------------------------------------------------------
# 41.4: cancellation
# ---------------------------------------------------------------------------

class CancelToken:
    """One per run. Anything may read `cancelled`; `cancel` is called from
    the event loop, or from another thread with `cancel_threadsafe`."""

    def __init__(self):
        self.cancelled = False
        self.reason = ""
        self._event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def cancel(self, reason: str = "cancelled") -> None:
        if not self.cancelled:
            self.cancelled, self.reason = True, reason
        if self._event is not None:
            self._event.set()

    def cancel_threadsafe(self, reason: str = "cancelled") -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self.cancel, reason)
        else:
            self.cancel(reason)

    async def wait(self) -> None:
        if self._event is None:
            self._event, self._loop = asyncio.Event(), asyncio.get_running_loop()
            if self.cancelled:
                self._event.set()
        await self._event.wait()


@dataclass
class CancelScope:
    token: CancelToken
    deadline: float | None = None

    def check(self) -> None:
        if self.token.cancelled:
            raise Cancelled(self.token.reason)
        if self.deadline and time.monotonic() > self.deadline:
            raise Cancelled("deadline exceeded")

    def child(self, timeout_s: float | None) -> "CancelScope":
        # A child never outlives its parent, even if it asks for longer.
        own = None if timeout_s is None else time.monotonic() + timeout_s
        both = [d for d in (self.deadline, own) if d is not None]
        return CancelScope(self.token, min(both) if both else None)

    async def run(self, aw):
        """Await `aw`, and stop WAITING when the scope is cancelled or its
        deadline passes. That is all it stops: whatever `aw` set going on
        the far side may still complete (tier two of section 41.4)."""
        task = asyncio.ensure_future(aw)
        stop = asyncio.ensure_future(self.token.wait())
        try:
            done, _ = await asyncio.wait({task, stop}, timeout=self.remaining(),
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            if not task.done():
                task.cancel()               # we stop waiting; that is all
        if task in done:
            return task.result()
        self.check()                        # says why: cancelled, or the deadline
        raise Cancelled("deadline exceeded")

    def remaining(self) -> float | None:
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())


async def shielded(aw):
    """Run `aw` to the end even if this task is cancelled meanwhile. The
    cancellation is DEFERRED, not refused: it is raised here, once `aw` has
    finished and whatever it was writing is written."""
    task = asyncio.ensure_future(aw)
    deferred = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as cancel:
            if task.cancelled():
                raise
            deferred = cancel
    if deferred is not None:
        task.exception()                    # retrieved, so it is not reported as lost
        raise deferred
    return task.result()


async def execute_effectful(call: ToolCall, ctx, scope: CancelScope) -> ToolResult:
    scope.check()                                   # cheap to cancel here
    rec = ctx.ledger.intent(call)                   # section 39.3.1, write 1
    observation = await shielded(                   # cancellation DEFERRED
        ctx.ledger.commit(rec, call))               # the effect, then write 2
    scope.check()                                   # now it may fire
    return ToolResult.of(call, observation)


async def execute_uncancellable(call: ToolCall, ctx, scope: CancelScope) -> ToolResult:
    """Section 41.4.3. It is not started if it cannot finish in the time
    left; once started it is waited for, because nothing else is honest."""
    need, left = ctx.tools.max_duration_s(call.name), scope.remaining()
    if left is not None and left < need:
        return ToolResult.skipped(call, f"it cannot be interrupted and may take {need:.0f} s; "
                                        f"{left:.0f} s remain")
    observation = await shielded(in_thread(ctx, ctx.tools.execute, call, ctx.capability))
    scope.check()
    return ToolResult.of(call, observation)


def in_thread(ctx, fn, *args, **kwargs):
    """Run a blocking call on the context's own pool, with this task's
    context variables. Not the event loop's default executor: that one is
    joined when the loop closes, and a cancelled step would wait for every
    thread it had stopped waiting for."""
    call = functools.partial(contextvars.copy_context().run, fn, *args, **kwargs)
    return asyncio.get_running_loop().run_in_executor(ctx.pool, call)


# ---------------------------------------------------------------------------
# 41.5: shared mutable state
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MemoryWrite:
    key: str
    value: Any


class Context:
    """What concurrent branches would otherwise share: a key-value
    scratch space and the long-term memory writes of this step."""

    def __init__(self, values: dict[str, Any] | None = None):
        self.values: dict[str, Any] = dict(values or {})
        self.memory: list[MemoryWrite] = []

    def get(self, k, default=None):
        return self.values.get(k, default)

    def set(self, k, v) -> None:
        self.values[k] = v


@dataclass
class Branch:
    """A concurrent branch gets a COPY-ON-WRITE view. Reads fall through
    to the parent; writes land in the overlay and are merged explicitly."""
    parent: Context
    overlay: dict[str, Any] = field(default_factory=dict)
    memory_writes: list[MemoryWrite] = field(default_factory=list)

    def get(self, k): return self.overlay.get(k, self.parent.get(k))
    def set(self, k, v): self.overlay[k] = v

    # --- not printed ---------------------------------------------------------
    def remember(self, key: str, value: Any) -> None:
        self.memory_writes.append(MemoryWrite(key, value))


BRANCH: contextvars.ContextVar[Branch | None] = contextvars.ContextVar("branch", default=None)


def current_branch() -> Branch:
    """The calling tool's view of the shared context. A context variable,
    which asyncio copies into each task and in_thread copies into each
    thread, so a tool never needs to be handed its branch."""
    branch = BRANCH.get()
    if branch is None:
        raise LookupError("no branch: this tool was not called from a step")
    return branch


def merge(branches: list[Branch], parent: Context,
          resolve: Callable[[str, list[Any]], Any]) -> None:
    keys = {k for b in branches for k in b.overlay}
    for k in sorted(keys):                  # the context ends up in a prompt: fixed order
        vals = [b.overlay[k] for b in branches if k in b.overlay]
        parent.set(k, vals[0] if len(vals) == 1 else resolve(k, vals))
    for b in branches:                      # only the survivors were passed in
        parent.memory.extend(b.memory_writes)


class Conflict(Exception):
    pass


def keep_all(key: str, values: list[Any]) -> list:
    """For findings: every branch's contribution, in branch order."""
    out = []
    for v in values:
        out.extend(v if isinstance(v, list) else [v])
    return out


def prefer_highest_confidence(key: str, values: list[Any]) -> Any:
    """For extracted values, each a mapping with a `confidence`."""
    return max(values, key=lambda v: v.get("confidence", 0.0) if isinstance(v, dict) else 0.0)


def raise_conflict(key: str, values: list[Any]) -> Any:
    """For anything where two branches disagreeing is a bug."""
    if all(v == values[0] for v in values):
        return values[0]
    raise Conflict(f"{key}: {len(values)} branches wrote different values")


class AtomicBudget:
    """The one thing branches DO share. Check and increment are a single
    operation, or it is not a budget."""

    def __init__(self, limit: float):
        self.limit, self.spent = limit, 0.0
        self._lock = threading.Lock()

    def try_spend(self, amount: float) -> bool:
        with self._lock:
            if self.spent + amount > self.limit:
                return False
            self.spent += amount
            return True


# ---------------------------------------------------------------------------
# 41.6: speculation
# ---------------------------------------------------------------------------

def worth_speculating(p: float, saves_s: float, cost_usd: float,
                      usd_per_second: float = 0.002) -> bool:
    """Expected latency saved, priced, against expected money wasted."""
    return usd_per_second * p * saves_s > (1 - p) * cost_usd


def may_speculate(call: ToolCall, tools: ToolPlane) -> bool:
    return tools.effect_class(call.name) == Effect.READ


# ---------------------------------------------------------------------------
# 41.3 and 41.7: one wave, one step
# ---------------------------------------------------------------------------

@dataclass
class StepContext:
    """What a step's tool calls need. Ephemeral, like section 39.2's
    RunContext, of which it is a part."""
    tools: Any                              # durable.ToolPlane
    capability: Any
    ledger: Any                             # intent(call) -> rec; commit(rec, call) -> str
    shared: Context = field(default_factory=Context)
    resolve: Callable[[str, list[Any]], Any] = raise_conflict
    pool: ThreadPoolExecutor = field(default_factory=lambda: ThreadPoolExecutor(8))


async def execute_one(call: ToolCall, ctx: StepContext, scope: CancelScope,
                      policy: WavePolicy, branch: Branch) -> ToolResult:
    BRANCH.set(branch)                           # this task's view of shared state (41.5)
    mine = scope.child(ctx.tools.deadline(call))
    try:
        mine.check()
        if not is_read(call, ctx.tools):
            result = await execute_effectful(call, ctx, mine)           # 41.4.1
        elif not ctx.tools.cancellable(call.name):
            result = await execute_uncancellable(call, ctx, mine)       # 41.4.3
        else:
            result = ToolResult.of(call, await mine.run(
                in_thread(ctx, ctx.tools.execute, call, ctx.capability)))
    except Cancelled:
        scope.check()                            # the STEP was cancelled: let it go up
        result = ToolResult.failed(call, "it did not answer before its own deadline")
    except Exception as e:
        result = ToolResult.failed(call, e)      # a value, not an exception
    if not result.ok and policy is WavePolicy.ALL_OR_NOTHING:
        raise WaveFailed(result)                 # let the group cancel siblings
    return result


async def run_wave(wave: list[ToolCall], ctx: StepContext, scope: CancelScope,
                   policy: WavePolicy) -> list[ToolResult]:
    branches = [Branch(ctx.shared) for _ in wave]                       # 41.5
    failed = None
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(execute_one(c, ctx, scope, policy, b))
                     for c, b in zip(wave, branches)]
    except* WaveFailed as group:                 # ALL_OR_NOTHING: siblings were cancelled
        failed = _leaf(group).result
    if failed is not None:                       # the error only, and nothing merges
        return [failed if c is failed.call else
                ToolResult.skipped(c, "a call it was grouped with failed") for c in wave]
    results = [t.result() for t in tasks]        # emission order, section 41.2.2
    merge([b for b, r in zip(branches, results) if r.ok],
          ctx.shared, ctx.resolve)               # only successful branches merge
    return results


async def execute_step(ctx: StepContext, calls: list[ToolCall],
                       scope: CancelScope) -> list[ToolResult]:
    done: dict[str, ToolResult] = {}
    halted, stop = False, None
    for wave in waves(calls, ctx.tools):                       # 41.2.1
        if halted and not all(is_read(c, ctx.tools) for c in wave):
            for c in wave:                                     # 41.2.3: no writes after a failure
                done[c.id] = ToolResult.skipped(c, "an earlier call in this turn failed")
            continue
        try:
            scope.check()
            results = await run_wave(wave, ctx, scope,         # 41.3
                                     policy_for(wave, ctx.tools))
        except* Cancelled as group:
            stop = _leaf(group)
        if stop is not None:
            stop.finished = list(done.values())                # 41.4.2: what was done
            raise stop                                         # goes up with the reason
        done.update((r.call.id, r) for r in results)
        halted = halted or any(not r.ok for r in results)
    return [done[c.id] for c in calls]                         # emission order, 41.2.2


def _leaf(group: BaseExceptionGroup) -> BaseException:
    while isinstance(group, BaseExceptionGroup):
        group = group.exceptions[0]
    return group


# ---------------------------------------------------------------------------
# Ledgers: where execute_effectful's two writes go
# ---------------------------------------------------------------------------

def step_context(tools, capability, **kw) -> StepContext:
    """A StepContext with an in-memory ledger: a step outside a durable run."""
    ctx: StepContext | None = None
    ctx = StepContext(tools=tools, capability=capability,
                      ledger=MemoryLedger(lambda: ctx), **kw)
    return ctx


class MemoryLedger:
    """For a step that is not part of a durable run. Same two writes, into
    a list, so a test can see their order."""

    def __init__(self, ctx_getter: Callable[[], StepContext]):
        self._ctx = ctx_getter
        self.records: list[dict] = []

    def intent(self, call: ToolCall) -> dict:
        rec = {"call": call.id, "tool": call.name, "status": "intent",
               "key": idempotency_key("step", call)}
        self.records.append(rec)
        return rec

    async def commit(self, rec: dict, call: ToolCall) -> str:
        ctx = self._ctx()
        observation = await in_thread(ctx, ctx.tools.execute, call, ctx.capability,
                                      idempotency_key=rec["key"])
        rec["status"] = "failed" if observation.startswith("ERROR") else "ok"
        return observation


class StoreLedger:
    """Chapter 39's effect ledger, written in two halves so that the effect
    between them can be awaited. For a call the ledger already knows (a
    batch resumed after a crash) the kernel's own path decides, unchanged."""

    def __init__(self, kernel: DurableKernel, run: RunContext, step: Callable[[], StepContext]):
        self.kernel, self.run, self._step = kernel, run, step

    def intent(self, call: ToolCall) -> EffectRecord | None:
        if _ledger_entry(self.run.state, call) is not None:
            return None                         # known: section 39.4 has settled it
        state = self.run.state
        rec = EffectRecord(run_id=state.run_id, step=state.step, tool=call.name,
                           fingerprint=call_fingerprint(call),
                           idempotency_key=idempotency_key(state.run_id, call),
                           effect_class=self.run.tools.effect_class(call.name),
                           status="intent", at=time.time())
        state.effects.append(rec)
        self.kernel.store.checkpoint(state, self.run.lease)        # write 1
        return rec

    async def commit(self, rec: EffectRecord | None, call: ToolCall) -> str:
        ctx = self._step()
        if rec is None:
            return await in_thread(ctx, self.kernel._effectful, self.run, call)
        observation = await in_thread(ctx, self.run.tools.execute, call, self.run.capability,
                                      idempotency_key=rec.idempotency_key)
        rec.status = "ok" if not observation.startswith("ERROR") else "failed"
        rec.result_sha256 = durable.BLOBS.put(observation)
        rec.finished_at = time.time()
        self.kernel.store.checkpoint(self.run.state, self.run.lease)   # write 2
        return observation


# ---------------------------------------------------------------------------
# The step executor under Chapter 39's kernel
# ---------------------------------------------------------------------------

class ParallelKernel(DurableKernel):
    """DurableKernel, with one difference: the tool calls of a model turn
    are run by execute_step. Reads that are independent run together; a
    write runs alone and through the ledger; results go back in the order
    the model emitted the calls. While a step runs, a watcher looks for a
    cancel request on the run's row (section 41.4) and for nothing else."""

    WATCH_EVERY_S = 0.02
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool")

    def _next_event(self, ctx: RunContext) -> Event:
        rs = ctx.state
        if rs.machine is not S.EXECUTING_TOOLS:
            return super()._next_event(ctx)
        results: dict[str, str] = {}
        todo: list[ToolCall] = []
        for call in rs.pending_calls:           # the same two gates as section 39.7
            if call_fingerprint(call) in rs.seen_calls:
                results[call.id] = repeat_observation(call, rs)
            elif self.policy.check(rs, Action.tool(call)) is Decision.DENY:
                results[call.id] = denied_observation(call)
            else:
                todo.append(call)
        if todo:
            for r in self._run(self._step(ctx, todo)):
                results[r.call.id] = r.content
        return Event.tool_results(rs, [results[c.id] for c in rs.pending_calls])

    async def _step(self, ctx: RunContext, calls: list[ToolCall]) -> list[ToolResult]:
        step: StepContext | None = None
        step = StepContext(tools=self.tools, capability=ctx.capability, pool=self.pool,
                           ledger=StoreLedger(self, ctx, lambda: step))
        token = CancelToken()
        limit = self.cfg.step_deadline_s
        scope = CancelScope(token, None if limit is None else time.monotonic() + limit)

        async def watch() -> None:
            while not token.cancelled:
                if reason := self.store.cancel_requested(ctx.state.run_id):
                    token.cancel(reason)
                await asyncio.sleep(self.WATCH_EVERY_S)

        watcher = asyncio.ensure_future(watch())
        try:
            return await execute_step(step, calls, scope)
        finally:
            watcher.cancel()

    @staticmethod
    def _run(coro):
        """asyncio.run, and a simulated crash comes out as itself: the kill
        switch of section 39.8 raises inside a task, and a task group
        reports what its tasks raise as a group."""
        try:
            return asyncio.run(coro)
        except BaseExceptionGroup as group:
            leaf = _leaf(group)
            if isinstance(leaf, SimulatedCrash):
                raise leaf from None
            raise
