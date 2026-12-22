"""executor.py: a step's tool calls, and bounded sub-tasks (section 98.3).

Chapter 41's waves, with a policy decision per call and a credential grant
per execution. An `ask` anywhere in a wave stops the wave before any of its
calls runs; calls in earlier waves are committed first. Every result
carries the rule and bundle version that allowed it.
"""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field

from concurrency import waves                      # section 41.2
from durable import Effect
from agentplatform.kernel.runs import RunContext, RunSpec, SubtaskSpec
from agentplatform.tools.spec import ToolResult
from agentplatform.types import ToolCall


class PolicyViolation(Exception):
    pass


@dataclass
class ToolPhase:
    committed: list[ToolResult]
    approval_for: list[ToolCall] = field(default_factory=list)
    rest: list[ToolCall] = field(default_factory=list)

    @property
    def needs_approval(self) -> bool:
        return bool(self.approval_for)

    @classmethod
    def suspend(cls, committed, *, approval_for, rest) -> "ToolPhase":
        return cls(list(committed), list(approval_for), list(rest))

    @classmethod
    def done(cls, committed) -> "ToolPhase":
        return cls(list(committed))


def denied_observation(call: ToolCall, d) -> ToolResult:
    """A denial is information the model reads (section 98.2), not a failure."""
    return ToolResult(call.name, "", False, None, "denied",
                      f"Policy refused this call ({d.reason}). {d.note}".strip(),
                      call_id=call.id, policy_rule=d.rule_id, bundle_version=d.bundle_version)


async def gather_cancellable(coros: list, *, scope) -> list:
    """Section 41.4: the wave stops waiting when the run is cancelled."""
    if not coros:
        return []
    return list(await scope.run(asyncio.gather(*coros)))


async def execute_tools(ctx: RunContext, calls: list[ToolCall]) -> ToolPhase:
    committed: list[ToolResult] = []
    for wave in waves(calls, ctx.tools):                            # §41.2
        decisions = [ctx.policy.decide(c, ctx.call_ctx, ctx.policy_state)
                     for c in wave]
        # An ASK anywhere in the wave stops the wave before any call runs:
        # approving one call of a wave must not have raced its siblings.
        asks = [c for c, d in zip(wave, decisions) if d.kind == "ask"]
        if asks:
            return ToolPhase.suspend(committed, approval_for=asks, rest=calls)
        runnable = [(c, d) for c, d in zip(wave, decisions) if d.kind == "allow"]
        denied = [denied_observation(c, d) for c, d in zip(wave, decisions)
                  if d.kind == "deny"]
        results = await gather_cancellable(
            [run_one(ctx, c, d) for c, d in runnable], scope=ctx.scope)   # §41.4
        committed += results + denied
        await ctx.checkpoint_effects(results)                       # §39.3.1
    return ToolPhase.done(committed)

async def run_one(ctx: RunContext, call: ToolCall, d: Decision) -> ToolResult:
    spec = ctx.tools.spec(call.name, ctx.config.tool_version(call.name))
    if spec.effect.klass != Effect.READ:
        rec = await ctx.record_intent(call, spec)                   # intent first (§39.3.1)
        if rec.status == "ok":                                      # done before a crash
            return await ctx.recorded_result(rec)
    grant = await ctx.broker.grant(ctx.state.principal, spec, ctx.state.run_id,
                                   ttl_s=spec.max_duration_s + 30)
    result = await ctx.tools.execute(call, grant, ctx.call_ctx)
    return result.with_policy(d.rule_id, ctx.policy.bundle_version)


def spawn_subtasks(ctx: RunContext, specs: list[SubtaskSpec]) -> list[RunSpec]:
    parent, limits = ctx.state, ctx.config.subtasks
    if parent.depth >= 1:
        raise PolicyViolation("sub-tasks may not spawn sub-tasks")    # §60.2
    if len(specs) > limits.max_fanout:
        raise PolicyViolation(f"fan-out {len(specs)} > {limits.max_fanout}")
    share = ctx.budget.remaining() * limits.budget_fraction / len(specs)
    return [RunSpec(run_id=child_id(parent.run_id, parent.step, i),   # derived (§40.5)
                    parent_id=parent.run_id, depth=parent.depth + 1,
                    agent=limits.agent or parent.agent,
                    goal=s.goal, inputs=s.inputs,
                    budget=ctx.budget.child(share),                   # §43.5
                    principal=parent.principal,                       # same identity
                    tools=restrict(ctx.config.tools, s.tools))        # never wider
            for i, s in enumerate(specs)]


def child_id(parent_id: str, step: int, i: int) -> str:
    """Derived, so a retried spawn recreates the same ids (section 40.5)."""
    return f"{parent_id}.s{step}.{i}-" + hashlib.sha256(
        f"{parent_id}:{step}:{i}".encode()).hexdigest()[:8]


def restrict(parent_tools: tuple[str, ...], wanted: tuple[str, ...] | None) -> tuple[str, ...]:
    """Never wider than the parent: a sub-task's tools are a subset."""
    if wanted is None:
        return tuple(parent_tools)
    names = {t.partition("@")[0] for t in wanted}
    return tuple(t for t in parent_tools if t.partition("@")[0] in names)


@dataclass(frozen=True)
class Spawn:
    call: ToolCall
    specs: list[SubtaskSpec]


SPAWN_TOOL = {"name": "spawn_subtasks", "description":
              "Split independent work into up to four sub-tasks that run in parallel and report "
              "back. Sub-tasks cannot split further.",
              "parameters": {"type": "object", "properties": {"tasks": {"type": "array"}},
                             "required": ["tasks"]}}


def find_spawn(calls: list[ToolCall]) -> Spawn | None:
    for c in calls:
        if c.name == "spawn_subtasks":
            return Spawn(c, [SubtaskSpec(t["goal"], t.get("inputs", {}),
                                         tuple(t["tools"]) if t.get("tools") else None)
                             for t in c.arguments.get("tasks", [])])
    return None
