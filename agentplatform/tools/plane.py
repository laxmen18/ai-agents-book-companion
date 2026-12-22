"""plane.py: the tool plane as the other planes see it (section 96.5.1).

`ToolPlaneService` implements the `ToolPlane` interface: `select`, `execute`,
`spec`. Around the printed executor it adds what turns exceptions into
observations the model can read (invalid arguments, a refused egress, a
handler's crash, an open breaker) and the per-run view the kernel's wave
planner needs (`RunTools`: effect class and resources per call, section 41.2).
"""
from __future__ import annotations

import dataclasses
from time import monotonic

from durable import UNKNOWN, Effect, idempotency_key
from agentplatform.types import ToolCall
from agentplatform.tools.executor import Executor, InvalidArguments
from agentplatform.tools.permissions import Capability
from agentplatform.tools.registry import Registry, ToolNotVisible, select
from agentplatform.tools.sandbox import SandboxViolation
from agentplatform.tools.spec import RunToolSet, ToolResult, ToolSpec


class ToolPlaneService:
    def __init__(self, registry: Registry, executor: Executor):
        self.registry, self.executor = registry, executor
        self.flags: list[tuple[str, str]] = []        # (run, tool): named a tool it was not shown

    # -- the interface ----------------------------------------------------------
    def select(self, product: str, query: str, k: int,
               capability: Capability | None = None) -> list[ToolSpec]:
        cap = capability or Capability("", frozenset({"*"}), None, 0, float("inf"))
        chosen = select(product, cap, query, self.registry, k)
        return [t for t in chosen if not self.executor.breakers.is_open(t.name)]

    def spec(self, name: str, version: str | None = None) -> ToolSpec:
        if version is None:
            return self.registry.pinned(name)
        if "." not in version:                       # a major from the config: newest in it
            return self.registry.store.active(name, version)
        return self.registry.store.get(name, version)

    async def execute(self, call, grant, ctx) -> ToolResult:
        try:
            spec = self.registry.pinned_for_run(ctx.run_id, call.name)
        except ToolNotVisible as e:
            self.flags.append((ctx.run_id, call.name))
            return ToolResult(call.name, "", False, None, "not_visible",
                              f"There is no tool named {call.name!r} available to you.",
                              call_id=call.id)
        if self.executor.breakers.is_open(spec.name):
            return ToolResult(spec.name, spec.version, False, None, "unavailable",
                              f"{spec.name} is temporarily unavailable; plan without it.",
                              call_id=call.id)
        started = monotonic()
        key = None
        if spec.effect.klass != Effect.READ:
            # The key the kernel recorded the intent under (section 39.3.1); a
            # keyed tool receives it, so the far side can recognise a repeat.
            key = idempotency_key(ctx.run_id, call)
            if spec.idempotency == "keyed":
                call = ToolCall(call.id, call.name, {**call.arguments, "idempotency_key": key})
        try:
            result = await self.executor.execute(call, grant, ctx)
        except InvalidArguments as e:
            self.executor.metrics.invalid_call(spec)
            return ToolResult.error(spec, "invalid_arguments",
                                    "The call was not made. " + "; ".join(e.problems)
                                    ).for_call(call.id)
        except SandboxViolation as e:
            self.executor.breakers.record(spec.name, False)
            return ToolResult.error(spec, "permission", str(e)).for_call(call.id)
        except (ValueError, KeyError, RuntimeError) as e:
            self.executor.breakers.record(spec.name, False)
            self.executor.metrics.observe(spec, None, started, ok=False, error_class="tool_error")
            return dataclasses.replace(ToolResult.error(
                spec, "tool_error", str(e)[:500], retryable=spec.idempotency != "none"
            ).for_call(call.id), idempotency_key=key)
        self.executor.breakers.record(spec.name, result.ok)
        if not result.ok and result.error_class == "timeout":
            self.executor.metrics.by_tool[spec.ref].timeouts += 1
        return dataclasses.replace(result.for_call(call.id), idempotency_key=key)

    # -- at run start --------------------------------------------------------------
    def pin_run(self, run_id: str, product: str, capability: Capability, task: str) -> RunToolSet:
        ts = self.registry.pin_run(run_id, product, capability, task)
        ts = RunToolSet(ts.run_id, ts.pins, [d for d in ts.definitions
                                             if not self.executor.breakers.is_open(d["name"])])
        self.registry.save_pins(ts)
        return ts

    def for_run(self, run_id: str) -> "RunTools":
        return RunTools(self, run_id)


class RunTools:
    """The plane bound to one run's pins: what Chapter 41's `waves` asks."""

    def __init__(self, plane: ToolPlaneService, run_id: str):
        self.plane, self.run_id = plane, run_id

    def spec(self, name: str, version: str | None = None) -> ToolSpec:
        try:
            return self.plane.registry.pinned_for_run(self.run_id, name)
        except ToolNotVisible:
            return _not_visible(name)       # execute() answers "not_visible" for it

    def effect_class(self, name: str) -> str:
        spec = self.spec(name)
        return Effect.DESTRUCTIVE if spec.status == "retired" else spec.effect.klass

    def resources_touched(self, call):
        try:
            r = self.spec(call.name).resources(call.arguments)
        except ToolNotVisible:
            return UNKNOWN
        return UNKNOWN if r is None else r

    async def execute(self, call, grant, ctx) -> ToolResult:
        return await self.plane.execute(call, grant, ctx)

    def select(self, product, query, k):
        return self.plane.select(product, query, k)


def _not_visible(name: str) -> ToolSpec:
    from agentplatform.tools.spec import CostModel, DeclaredEffect, SandboxProfile
    return ToolSpec(name=name, version="", description="", input_schema={}, output_schema={},
                    effect=DeclaredEffect(klass=Effect.READ), permissions=frozenset(),
                    cost=CostModel(), max_duration_s=0, cancellable=True, compensation=None,
                    sandbox=SandboxProfile(), egress=frozenset(), credentials=(),
                    idempotency="natural", owner="", status="retired", image="", review=None)
