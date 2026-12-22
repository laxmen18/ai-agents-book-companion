"""runs.py: what the kernel works on (sections 98.1 and 98.2).

`RunState` is section 39.2's durable half: every field is written to the
store, and losing one on a crash would lose something. `RunContext` is the
ephemeral half, rebuilt on every resume from the state, the product's
configuration and the planes. `S` is the platform's thirteen states.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

from concurrency import CancelScope
from durable import EffectRecord
from agentplatform.sdk.config import AgentConfig
from agentplatform.tools.permissions import Capability
from agentplatform.types import Message, ToolCall

class S(str, Enum):
    START = "start"
    AWAITING_MODEL = "awaiting_model"
    EXECUTING_TOOLS = "executing_tools"
    AWAITING_SUBTASKS = "awaiting_subtasks"      # new: bounded sub-tasks (§98.3.2)
    AWAITING_APPROVAL = "awaiting_approval"
    NEEDS_BUDGET = "needs_budget"                # §43.5: suspend, do not kill
    MODEL_PAUSED = "model_paused"                # new: gateway PauseRequested (§97.3)
    BACKING_OFF = "backing_off"
    CANCELLING = "cancelling"                    # new: draining in-flight effects
    ANSWERED = "answered"
    BUDGET_EXHAUSTED = "budget_exhausted"
    CANCELLED = "cancelled"                      # new
    FAILED = "failed"

TERMINAL = {S.ANSWERED, S.BUDGET_EXHAUSTED, S.CANCELLED, S.FAILED}
SUSPENDED = {S.AWAITING_SUBTASKS, S.AWAITING_APPROVAL, S.NEEDS_BUDGET,
             S.MODEL_PAUSED, S.BACKING_OFF}      # holds no worker


@dataclass
class RunState:                          # §39.2's durable half: every field
    # it declared, and five more.
    run_id: str = ""
    principal: str = ""
    tenant: str = ""
    session_id: str | None = None
    goal: str = ""
    inputs: dict = field(default_factory=dict)
    machine: S = S.START
    step: int = 0
    seq: int = 0
    spent_usd: float = 0.0
    tool_calls_made: int = 0
    effects: list[EffectRecord] = field(default_factory=list)
    pinned: list[str] = field(default_factory=list)
    pending_calls: list[ToolCall] = field(default_factory=list)
    answer: str | None = None
    note: str | None = None
    started_at: float = 0.0
    suspended_at: float | None = None
    resume_key: str | None = None
    approval_id: str | None = None
    approved_calls: list[str] = field(default_factory=list)   # call hashes an approval covered
    children: list[str] = field(default_factory=list)
    tool_counts: dict = field(default_factory=dict)        # by tool, for cumulative policy
    suspended_seq: int | None = None                        # the step it suspended at
    reclaims: int = 0
    served_by: str = ""                     # the model that wrote the last completion
    agent: str = ""                      # whose AgentConfig drives this run
    parent_id: str | None = None         # set on a sub-task (§98.3.2)
    depth: int = 0
    assembler_version: str = ""          # pinned when the run starts (§100.5)
    trace_id: str = ""                   # one trace across every worker (§102.1)

    # Read by section 102.1.3's resume_trace; derived, so nothing more is stored.
    @property
    def last_step_span_id(self) -> str:
        from agentplatform.observe.spans import span_id_for
        return span_id_for(self.trace_id, self.seq)

    @property
    def suspend_span_id(self) -> str:
        from agentplatform.observe.spans import span_id_for
        return span_id_for(self.trace_id, self.suspended_seq or self.seq)

    @property
    def resume(self) -> "Resume":
        return Resume((self.resume_key or "").split(":")[0] or "nothing")

    def suspended_for(self) -> float:
        return time.time() - self.suspended_at if self.suspended_at else 0.0


@dataclass(frozen=True)
class Resume:
    kind: str                        # approval, topup, children, route_healthy, timer


@dataclass(frozen=True)
class SubtaskSpec:
    goal: str
    inputs: dict = field(default_factory=dict)
    tools: tuple[str, ...] | None = None          # a subset of the parent's; None: the same


@dataclass(frozen=True)
class RunSpec:
    """What the run API (or a parent) asks the store to create."""
    run_id: str
    agent: str
    goal: str
    principal: str
    tenant: str = ""
    inputs: dict = field(default_factory=dict)
    parent_id: str | None = None
    depth: int = 0
    budget: Any = None                            # a RunBudget carved from a parent, or None
    tools: tuple[str, ...] = ()
    session_id: str | None = None
    cls: str = "standard"
    priority: int = 0
    trigger_untrusted: bool = False
    release: str = ""

    @classmethod
    def new(cls, *, product: str, tenant: str, release: str, principal: str, input: dict,
            trigger, budget) -> "RunSpec":
        """What the run service creates (section 103.1.1)."""
        import uuid
        goal = input.get("goal") or input.get("question") or input.get("text") or json.dumps(input)
        return cls(run_id=f"run_{uuid.uuid4().hex[:20]}", agent=product, goal=goal,
                   principal=principal, tenant=tenant, inputs=dict(input), budget=budget,
                   trigger_untrusted=bool(getattr(trigger, "untrusted", False)), release=release)

    @property
    def id(self) -> str:
        return self.run_id

    def public(self) -> dict:
        return {"id": self.run_id, "agent": self.agent, "release": self.release,
                "status": "queued"}


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    agent: str
    tenant: str
    status: str
    machine: str
    seq: int


@dataclass(frozen=True)
class WorkItem:
    run_id: str
    cls: str
    not_before: float = 0.0
    priority: int = 0


@dataclass(frozen=True)
class Event:
    kind: str
    data: dict = field(default_factory=dict)
    at: float = 0.0
    seq: int = 0

    @staticmethod
    def _e(kind, **data) -> "Event":
        return Event(kind, data, time.time())

    @classmethod
    def cancel(cls, reason: str = "requested") -> "Event":
        return cls._e("cancel", reason=reason)

    @classmethod
    def budget_exhausted(cls, e) -> "Event":
        return cls._e("budget_exhausted", level=getattr(e, "level", ""), detail=str(e))

    @classmethod
    def model_paused(cls, reason: str) -> "Event":
        return cls._e("model_paused", reason=reason)

    @classmethod
    def rate_limited(cls, delay_s: float) -> "Event":
        return cls._e("rate_limited", delay_s=delay_s)

    @classmethod
    def model_failed(cls, error: str) -> "Event":
        return cls._e("model_failed", error=error)

    @classmethod
    def completion(cls, resp, fingerprint: str, cost_usd: float = 0.0) -> "Event":
        m = resp.message
        return cls._e("completion", content=m.content,
                      calls=[[c.id, c.name, c.arguments] for c in m.tool_calls],
                      served_by=resp.served_by, fallback_depth=resp.fallback_depth,
                      fingerprint=fingerprint, cost_usd=cost_usd)

    @classmethod
    def from_gateway(cls, e) -> "Event":
        """Section 97.2.2's classes and 97.3's outcomes, as transitions."""
        from agentplatform.gateway.errors import NoModelAvailable, PauseRequested, ProviderError
        if isinstance(e, PauseRequested):
            return cls.model_paused(e.reason)
        if isinstance(e, NoModelAvailable):
            return cls.model_paused(str(e)) if e.on_exhausted == "pause" else \
                cls.model_failed(str(e))
        if isinstance(e, ProviderError) and e.error_class == "rate_limited":
            return cls.rate_limited(e.retry_after or 30.0)
        last = getattr(e, "last", None)              # AllModelsFailed: every model, transiently
        if getattr(last, "error_class", None) in ("rate_limited", "overloaded", "server_error",
                                                  "timeout"):
            return cls.rate_limited(30.0)            # back off holding no worker (96.4.3)
        return cls.model_failed(f"{getattr(e, 'error_class', type(e).__name__)}: {e}")

    @classmethod
    def tool_results(cls, committed) -> "Event":
        return cls._e("tool_results", results=[_result_row(r) for r in committed])

    @classmethod
    def approval_requested(cls, approval_id: str, committed) -> "Event":
        return cls._e("approval_requested", approval_id=approval_id,
                      results=[_result_row(r) for r in committed])

    @classmethod
    def subtasks_started(cls, ids: list[str]) -> "Event":
        return cls._e("subtasks_started", children=list(ids))

    @classmethod
    def still_cancelling(cls, keys: list[str]) -> "Event":
        return cls._e("still_cancelling", waiting_on=list(keys))

    @classmethod
    def cancelled(cls, compensations) -> "Event":
        return cls._e("cancelled", compensations=list(compensations))

    @classmethod
    def resumed(cls, how: str, **data) -> "Event":
        """approved | denied | expired | topup | budget_expired | children_done |
        route_healthy | pause_expired | timer"""
        return cls._e(how, **data)


def _result_row(r) -> dict:
    return {"call_id": r.call_id, "tool": r.tool, "ok": r.ok,
            "text": r.observation(), "key": r.idempotency_key,
            "perm_tags": sorted(getattr(r, "perm_tags", ()) or ()),
            "policy_rule": r.policy_rule, "bundle": r.bundle_version, "in_doubt": r.in_doubt}


def call_hash(call: ToolCall) -> str:
    return hashlib.sha256(json.dumps([call.name, call.arguments], sort_keys=True).encode()
                          ).hexdigest()[:24]


def to_json(rs: "RunState") -> str:
    d = dataclasses.asdict(rs)
    d["machine"] = rs.machine.value
    d["pending_calls"] = [[c.id, c.name, c.arguments] for c in rs.pending_calls]
    return json.dumps(d, sort_keys=True, default=str)


def from_json(text: str) -> "RunState":
    d = json.loads(text)
    d["machine"] = S(d["machine"])
    d["pending_calls"] = [ToolCall(*c) for c in d["pending_calls"]]
    d["effects"] = [EffectRecord(**e) for e in d["effects"]]
    return RunState(**d)


@dataclass
class RunContext:                        # §39.2's ephemeral half, on the platform
    state: RunState
    config: AgentConfig
    messages: list[Message]              # rebuilt from events, as before
    capability: Capability               # re-minted on every resume, as before
    lease: Lease
    call_ctx: CallContext                # §96.5.1: goes with every call to a plane
    policy_state: PolicyState            # what the policy engine knows of this run (§101.3)
    budget: RunBudget                    # this run's place in the stack (§98.4)
    scope: CancelScope                   # §41.4
    tools: ToolPlane
    policy: PolicyEngine
    broker: CredentialBroker
    sink: TraceSink
    model_window: int
    tool_definitions: list[dict]         # fixed for the run (§99.2)
    notes: list[str]                     # what the runtime tells the model: budget, staleness

    # Not printed: what the platform's RunContext also carries.
    store: Any = None                     # the run store, for intents and recorded results
    retrieve: list = field(default_factory=list)     # (corpus, query) the plan asked for
    _effects: list = field(default_factory=list)

    async def record_intent(self, call: ToolCall, spec: ToolSpec) -> EffectRecord:
        """Intent first (section 39.3.1), durable before the call is made. If a
        record for this call's key already exists, that record is returned:
        a crash after the call and before the commit finds it here."""
        from durable import idempotency_key
        key = idempotency_key(self.state.run_id, call)
        rec = EffectRecord(run_id=self.state.run_id, step=self.state.step, tool=call.name,
                           fingerprint=call_hash(call), idempotency_key=key,
                           effect_class=spec.effect.klass, at=time.time(),
                           compensation=spec.compensation)
        return await self.store.write_intent(rec)

    async def recorded_result(self, rec: EffectRecord) -> ToolResult:
        from agentplatform.tools.spec import Output, ToolResult
        text = await self.store.observation(rec.result_sha256)
        return ToolResult(rec.tool, "", True, Output(value=text, size=len(text)),
                          idempotency_key=rec.idempotency_key)

    async def checkpoint_effects(self, results: list[ToolResult]) -> None:
        """Mark the wave's effects done, with the observation by reference,
        before the next wave runs (section 39.3.1)."""
        for r in results:
            if r.idempotency_key:
                sha = await self.store.put_observation(r.observation())
                status = "ok" if r.ok else ("unknown" if r.in_doubt else "failed")
                self._effects.append(await self.store.finish_effect(
                    self.state.run_id, r.idempotency_key, status, sha))

    def pending_effect_records(self) -> list[EffectRecord]:
        out, self._effects = self._effects, []
        return out

    def add_note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)
