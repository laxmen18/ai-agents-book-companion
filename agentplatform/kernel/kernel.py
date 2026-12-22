"""kernel.py: the platform kernel and its worker loop (sections 98.7, 98.3.3).

`Kernel.advance` is one durable transition: check the loaded state, look
for a cancel, get the next event from the planes, compute the new state
purely, check it, commit it with the next piece of work in one transaction.
`worker_loop` claims runs by class (the scheduler decides at every claim),
skips products the kill switch has halted, and gives the run back after
its class's steps per claim.
"""
from __future__ import annotations

import asyncio
import time
from collections import Counter
from dataclasses import dataclass, field, replace

from concurrency import CancelScope, CancelToken
from agentplatform.gateway.errors import GatewayError
from agentplatform.interfaces import CallContext
from agentplatform.kernel.budget import (BudgetExhausted, Level, RunBudget, TicketBook,
                                         admit_run, estimate_summary_cost)
from agentplatform.kernel.executor import (SPAWN_TOOL, execute_tools, find_spawn,
                                           spawn_subtasks)
from agentplatform.kernel.machine import check_invariants, transition
from agentplatform.kernel.runs import (S, SUSPENDED, TERMINAL, Event, RunContext, RunState,
                                       WorkItem, call_hash)
from agentplatform.kernel.store import Claim, ConcurrentModification, LeaseLost
from agentplatform.memory.assembler import assemble
from agentplatform.observe.spans import Span
from agentplatform.security.approvals import ApprovalRequest, calls_hash
from agentplatform.security.policy import PolicyState
from agentplatform.types import Message, ToolCall, TraceContext


class CorruptState(Exception):
    def __init__(self, run_id: str, violations):
        super().__init__(f"{run_id}: " + "; ".join(v.value for v in violations))
        self.run_id, self.violations = run_id, violations


class UnreachableMachineState(Exception):
    pass


def suspended_for(rs: RunState) -> float:
    return time.time() - rs.suspended_at if rs.suspended_at else 0.0


def stale_world_note(rs: RunState) -> str:
    mins = suspended_for(rs) / 60
    return (f"This run waited {mins:.0f} minutes before this step. Before acting, check that "
            "what you found earlier still holds; the situation may have changed (section 84.5).")


def next_work(rs: RunState, cfg) -> WorkItem | None:
    if rs.machine in TERMINAL:
        return None
    if rs.machine is S.BACKING_OFF:
        return WorkItem(rs.run_id, cfg.claim_class, time.time() + 30.0)
    if rs.machine in SUSPENDED:
        return None                         # woken by `fire`, holds no worker
    return WorkItem(rs.run_id, cfg.claim_class)


def span_for_transition(before: RunState, after: RunState, ev: Event, ctx: RunContext) -> Span:
    t = ctx.call_ctx.trace
    from agentplatform.observe.spans import span_id_for
    return Span(name="kernel.transition", trace_id=t.trace_id,
                span_id=span_id_for(t.trace_id, after.seq),
                parent_id=t.span_id, started_at=time.time(), tenant=ctx.call_ctx.tenant,
                product=ctx.call_ctx.product, run_id=after.run_id, step=after.step,
                attributes={"from": before.machine.value, "to": after.machine.value,
                            "event": ev.kind, "seq": after.seq})


def approval_request(ctx: RunContext, calls: list[ToolCall]) -> ApprovalRequest:
    """Built from the policy's decision on the first call that asked."""
    d = ctx.policy.decide(calls[0], ctx.call_ctx, ctx.policy_state)
    import itertools
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return ApprovalRequest(
        # Derived, not random: a worker that dies after asking and before its
        # commit asks again under the same id, and the approver sees one request.
        approval_id=f"ap-{ctx.state.run_id}-{ctx.state.step}-{calls_hash(calls)[:8]}",
        run_id=ctx.state.run_id, product=ctx.config.product, principal=ctx.state.principal,
        calls=tuple(calls), calls_hash=calls_hash(calls), route=d.approver or "",
        rule_id=d.rule_id or "", bundle_version=d.bundle_version,
        summary="; ".join(f"{c.name} {c.arguments}" for c in calls)[:500],
        evidence_refs=(), unusual=(), expires_at=now + timedelta(seconds=d.expires_in_s or 600),
        escalation=tuple(ctx.config.__dict__.get("escalation", ())))


async def in_flight_effects(ctx: RunContext) -> list:
    return [e for e in await ctx.store.effects(ctx.state.run_id) if e.status == "intent"]


async def request_cancellation(ctx: RunContext, pending) -> None:
    """Section 98.5.1's tiers. A cancellable tool is asked to stop; one that
    is not is left to finish. Either way the run waits in CANCELLING until
    no effect is in doubt; the effect's outcome is settled by reconciliation."""
    for e in pending:
        spec = ctx.tools.spec(e.tool)
        if spec.cancellable:
            await ctx.store.finish_effect(e.run_id, e.idempotency_key, "failed",
                                          await ctx.store.put_observation("cancelled"))


async def run_compensations(ctx: RunContext) -> list[str]:
    """Record the compensations owed for completed effects of a cancelled run."""
    return [f"{e.compensation} for {e.tool} ({e.idempotency_key[:8]})"
            for e in await ctx.store.effects(ctx.state.run_id)
            if e.status == "ok" and e.compensation]


async def resume_event(ctx: RunContext, approvals, store) -> Event:
    """Section 98.5.2: what woke the run, from its inbox, or a check of the
    condition it waits on. Nothing yet: a no-op event, and the run stays put."""
    rs = ctx.state
    if (ev := await store.take_inbox(rs.run_id)) is not None:
        return ev
    if rs.machine is S.AWAITING_APPROVAL and rs.approval_id:
        st = await approvals.status(rs.approval_id)
        if st.state == "approved":
            req = approvals.records[rs.approval_id].req
            pending = {call_hash(c) for c in rs.pending_calls}
            covers = [call_hash(c) for c in req.calls if call_hash(c) in pending]
            return Event.resumed("approved", approval_id=rs.approval_id, covers=covers)
        if st.state in ("denied", "expired"):
            return Event.resumed(st.state, approval_id=rs.approval_id)
    if rs.machine is S.MODEL_PAUSED and suspended_for(rs) > ctx.config.pause_limit_s:
        return Event.resumed("pause_expired")
    if rs.machine is S.BACKING_OFF:
        return Event.resumed("timer")
    return Event("noop")


class Kernel:
    def __init__(self, store: RunStore, gateway: ModelGateway, tools: ToolPlane,
                 memory: MemoryPlane, policy: PolicyEngine, broker: CredentialBroker,
                 approvals: ApprovalService, sink: TraceSink, configs: ConfigStore):
        self.store, self.gateway, self.tools = store, gateway, tools
        self.memory, self.policy, self.broker = memory, policy, broker
        self.approvals, self.sink, self.configs = approvals, sink, configs

    async def advance(self, ctx: RunContext) -> RunContext:
        """One durable transition. Called by the worker loop until the run
        suspends, terminates, or reaches max steps per claim."""
        rs = ctx.state
        if bad := check_invariants(rs):                             # §43.6: what was loaded
            raise CorruptState(rs.run_id, bad)                      # the worker repairs it
        if await self.store.cancel_requested(rs.run_id) and rs.machine not in (
                S.CANCELLING, *TERMINAL):
            event = Event.cancel()
        else:
            event = await self._next_event(ctx)
        new_state, emitted = transition(rs, event, ctx.config)      # pure (§18.2.2)
        if bad := check_invariants(new_state):                      # §43.6
            raise CorruptState(rs.run_id, bad)                      # never committed
        await self.store.checkpoint(new_state, emitted,
                                    effects=ctx.pending_effect_records(),
                                    enqueue=next_work(new_state, ctx.config),
                                    expected_seq=rs.seq, lease=ctx.lease)   # §98.6
        self.sink.emit(span_for_transition(rs, new_state, event, ctx))
        ctx.state = new_state
        ctx.messages += messages_for(emitted)           # what the model reads next
        return ctx

    async def _next_event(self, ctx: RunContext) -> Event:
        rs, cfg = ctx.state, ctx.config
        match rs.machine:
            case S.START | S.AWAITING_MODEL:
                if cfg.revalidate_after and suspended_for(rs) > cfg.revalidate_after:
                    ctx.add_note(stale_world_note(rs))              # §98.5.2
                assembled = await assemble(ctx, self.memory, self.tools)   # §100.5
                try:
                    ticket = await ctx.budget.reserve(
                        self.gateway.price(assembled.request))      # §98.4
                except BudgetExhausted as e:
                    return Event.budget_exhausted(e)
                try:
                    resp = await self.gateway.complete(
                        assembled.request, replace(ctx.call_ctx, budget_ticket=ticket.id))
                except GatewayError as e:                           # §97.2.2, §97.3
                    await ctx.budget.release(ticket)
                    return Event.from_gateway(e)        # pause, back off, or fail
                return Event.completion(resp, assembled.fingerprint, ctx.budget.last_settled)

            case S.EXECUTING_TOOLS:
                calls = rs.pending_calls
                if spawn := find_spawn(calls):
                    children = spawn_subtasks(ctx, spawn.specs)              # §98.3.2
                    await self.store.create_children(rs.run_id, children)
                    return Event.subtasks_started([c.run_id for c in children])
                phase = await execute_tools(ctx, calls)                      # §98.3.1
                if phase.needs_approval:
                    aid = await self.approvals.request(
                        approval_request(ctx, phase.approval_for))           # §101.4
                    return Event.approval_requested(aid, phase.committed)
                return Event.tool_results(phase.committed)

            case S.CANCELLING:
                pending = await in_flight_effects(ctx)
                if pending:
                    await request_cancellation(ctx, pending)                 # §98.5.1
                    return Event.still_cancelling([p.idempotency_key for p in pending])
                return Event.cancelled(await run_compensations(ctx))

            case s if s in SUSPENDED:
                return await resume_event(ctx, self.approvals, self.store)   # §98.5.2

        raise UnreachableMachineState(rs.machine)


    # -- not printed -------------------------------------------------------------------------
    async def start(self, ctx: RunContext) -> None:
        """At run start: pin tools for the run (section 99.2)."""


@dataclass
class WorkerConfig:
    worker_id: str
    lease_s: float = 60.0
    idle_poll_s: float = 0.05
    halted_poll_s: float = 0.2


class Shutdown(asyncio.Event):
    async def wait_for(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass


@dataclass(frozen=True)
class ClaimClass:
    name: str
    priority: int
    steps_per_claim: int
    floor: float


CLAIM_CLASSES = [ClaimClass("urgent", 1, 8, 0.20), ClaimClass("interactive", 2, 4, 0.35),
                 ClaimClass("standard", 3, 16, 0.20), ClaimClass("batch", 4, 32, 0.05)]


class Scheduler:
    """Section 98.3.3: at every claim, classes below their guaranteed share of
    the pool first, by priority; then the rest, by priority."""

    def __init__(self, pool_size: int, classes=CLAIM_CLASSES):
        self.pool_size, self.classes = pool_size, {c.name: c for c in classes}
        self.busy: Counter = Counter()

    def eligible_classes(self) -> list[str]:
        below = [c for c in self.classes.values()
                 if self.busy[c.name] < c.floor * self.pool_size]
        rest = [c for c in self.classes.values() if c not in below]
        key = lambda c: c.priority
        return [c.name for c in sorted(below, key=key) + sorted(rest, key=key)]

    def max_steps(self, cls: str) -> int:
        return self.classes[cls].steps_per_claim


@dataclass
class Metrics:
    counts: Counter = field(default_factory=Counter)

    def inc(self, name: str, **labels) -> None:
        self.counts[(name, tuple(sorted(labels.items())))] += 1


@dataclass
class Deps:
    store: object
    scheduler: Scheduler
    killswitch: object
    configs: object
    planes: "Planes"
    shutdown: Shutdown = field(default_factory=Shutdown)
    metrics: Metrics = field(default_factory=Metrics)


async def worker_loop(cfg: WorkerConfig, kernel: Kernel, deps: Deps) -> None:
    while not deps.shutdown.is_set():
        if await deps.killswitch.platform_halted():
            await deps.shutdown.wait_for(cfg.halted_poll_s)
            continue
        claim = await deps.store.claim(worker_id=cfg.worker_id,
                                       classes=deps.scheduler.eligible_classes(),
                                       exclude_products=await deps.killswitch.halted(),
                                       lease_s=cfg.lease_s)
        if claim is None:
            await deps.shutdown.wait_for(cfg.idle_poll_s)
            continue
        try:
            ctx = await rebuild_context(claim, kernel, deps)         # §39.2, re-mint
            for _ in range(deps.scheduler.max_steps(claim.cls)):     # §98.3.3
                ctx = await kernel.advance(ctx)
                if ctx.state.machine in TERMINAL or ctx.state.machine in SUSPENDED:
                    break
            else:
                await deps.store.yield_run(claim, not_before=0)      # fairness
        except (LeaseLost, ConcurrentModification):                  # fenced: §42.2
            deps.metrics.inc("lease_lost", cls=claim.cls)
        except Exception as e:
            await deps.store.fail_or_dlq(claim, e)                   # §42.3.3; repair first
        finally:
            await deps.store.release(claim)


@dataclass
class Planes:
    """What rebuild_context needs from each plane."""
    tools: object                    # ToolPlaneService
    policy: object                   # PolicyLibrary
    broker: object
    sink: object
    tickets: TicketBook
    stacks: dict                     # tenant -> BudgetStack (shared across that tenant's runs)
    mint: object                     # (RunState, AgentConfig) -> Capability
    model_window: int = 200_000


async def rebuild_context(claim: Claim, kernel: Kernel, deps: Deps) -> RunContext:
    """Section 39.2: everything ephemeral, rebuilt from the state, the
    configuration and the planes. The capability is re-minted, not restored."""
    rs = await deps.store.load(claim.run_id)
    cfg = deps.configs.agent(rs.agent)
    planes = deps.planes
    cap = planes.mint(rs, cfg)
    events = await deps.store.events(rs.run_id)
    if planes.tools.registry.store.pins(rs.run_id) is None:
        planes.tools.pin_run(rs.run_id, cfg.product, cap, rs.goal)
    tools = planes.tools.for_run(rs.run_id)
    defs = [d for d in planes.tools.registry.pin_definitions(rs.run_id)]
    if cfg.subtasks.max_fanout and rs.depth == 0:
        defs = sorted(defs + [SPAWN_TOOL], key=lambda t: t["name"])
    stack = planes.stacks[rs.tenant]
    budget = RunBudget(stack.child(Level("run", float(cfg.budgets.run_usd))))
    budget.stack.levels[-1].spent = rs.spent_usd
    try:                                          # §98.4: the final summary, held back
        budget.hold("final_summary", estimate_summary_cost(cfg))
    except BudgetExhausted:
        pass                                      # nothing left to hold back: it was used
    budget.book = planes.tickets
    trace = TraceContext(rs.trace_id or TraceContext.new().trace_id, TraceContext.new().span_id)
    call_ctx = CallContext(tenant=rs.tenant, product=cfg.product, run_id=rs.run_id, step=rs.step,
                           principal=rs.principal, route_hint=None, budget_ticket="",
                           trace=trace, cancel_scope=CancelScope(CancelToken()))
    state = PolicyState(rs.run_id, cfg.product, dict(rs.inputs), Counter(rs.tool_counts),
                        approved=set(rs.approved_calls))
    notes: list[str] = []
    budget.notes = notes
    ctx = RunContext(state=rs, config=cfg, messages=rebuild_messages(rs, events), capability=cap,
                     lease=claim.lease, call_ctx=call_ctx, policy_state=state, budget=budget,
                     scope=call_ctx.cancel_scope, tools=tools,
                     policy=RunPolicy(planes.policy.engine(cfg.product)), broker=planes.broker,
                     sink=planes.sink, model_window=planes.model_window, tool_definitions=defs,
                     notes=notes, store=deps.store)
    ctx.policy.ctx = ctx
    return ctx


class RunPolicy:
    """The product's engine, seen from one run: the calls a person approved
    are read from the run's state at each decision, so an approval applied
    by the transition counts in the same claim (section 101.4's binding)."""

    def __init__(self, engine):
        self.engine, self.ctx = engine, None

    @property
    def bundle_version(self) -> str:
        return self.engine.bundle_version

    def decide(self, call, call_ctx, state):
        if self.ctx is not None:
            state.approved = set(self.ctx.state.approved_calls)
        return self.engine.decide(call, call_ctx, state)


def rebuild_messages(rs: RunState, events: list[Event]) -> list[Message]:
    """The conversation, from the events alone (section 39.5)."""
    return [Message("user", rs.goal)] + messages_for(events)


def messages_for(events: list[Event]) -> list[Message]:
    """The messages a run's events add to its conversation."""
    out = []
    for e in events:
        d = e.data
        if e.kind == "completion":
            calls = [ToolCall(i, n, a) for i, n, a in d["calls"]]
            out.append(Message("assistant", d.get("content"), calls))
        elif e.kind in ("tool_results", "approval_requested"):
            for r in d.get("results", []):
                out.append(Message("tool", r["text"], tool_call_id=r["call_id"]))
        elif e.kind in ("denied", "expired"):
            out.append(Message("user", f"[runtime] The approval was {e.kind}. Choose another "
                                       "way, or report that you could not proceed."))
        elif e.kind == "children_done":
            out.append(Message("user", "[runtime] Sub-task results:\n" +
                               "\n".join(d.get("summaries", []))))
    return out
