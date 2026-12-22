"""interfaces.py: the contracts between the planes (section 96.5.1).

Every later chapter implements one of these. They are deliberately small;
everything a plane does beyond them is internal. `tests/contract/` checks
each implementation against them (section 96.7).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Protocol, TYPE_CHECKING

if TYPE_CHECKING:                       # annotations only; no import cycles at run time
    from concurrency import CancelScope
    from durable import EffectRecord, Event, Lease, RunState
    from agentplatform.types import (CostEstimate, Delta, ModelRequest, ModelResponse,
                                     ToolCall, TraceContext)
    from agentplatform.tools.registry import ToolSpec, ToolResult
    from agentplatform.memory.plane import MemoryCandidate, MemoryItem, Passage, SessionView
    from agentplatform.security.policy import Decision, PolicyState
    from agentplatform.security.broker import CredentialGrant
    from agentplatform.security.approvals import ApprovalRequest, ApprovalStatus
    from agentplatform.observe.pipeline import AuditEvent, Span
    from agentplatform.kernel.runs import RunRecord, RunSpec, WorkItem


class ModelGateway(Protocol):                          # Chapter 97
    async def complete(self, req: ModelRequest, ctx: CallContext) -> ModelResponse: ...
    async def stream(self, req: ModelRequest, ctx: CallContext) -> AsyncIterator[Delta]: ...
    def price(self, req: ModelRequest) -> CostEstimate: ...     # for budget reservation

@dataclass(frozen=True)
class CallContext:                                     # travels with every call
    tenant: str                  # the owning product team
    product: str
    run_id: str
    step: int
    principal: str               # who the run acts for (§101.1)
    route_hint: str | None       # e.g. "evidence_gathering"
    budget_ticket: str           # reservation from the kernel's RunBudget (Ch. 72)
    trace: TraceContext          # W3C trace context (§71)
    cancel_scope: CancelScope    # §41.4: cancelling the run reaches the call

class ToolPlane(Protocol):                             # Chapter 99
    def select(self, product: str, query: str, k: int) -> list[ToolSpec]: ...
    async def execute(self, call: ToolCall, grant: CredentialGrant,
                      ctx: CallContext) -> ToolResult: ...
    def spec(self, name: str, version: str | None = None) -> ToolSpec: ...

class MemoryPlane(Protocol):                           # Chapter 100
    async def session(self, run_id: str) -> SessionView: ...
    async def recall(self, principal: str, product: str, query: str,
                     k: int) -> list[MemoryItem]: ...
    async def retrieve(self, principal: str, corpus: str, query: str,
                       k: int) -> list[Passage]: ...   # permission-filtered
    async def propose_memory(self, item: MemoryCandidate, ctx: CallContext) -> None: ...

class PolicyEngine(Protocol):                          # Chapter 101, in-process
    def decide(self, call: ToolCall, ctx: CallContext, state: PolicyState) -> Decision: ...
    @property
    def bundle_version(self) -> str: ...

class CredentialBroker(Protocol):                      # Chapter 101
    async def grant(self, principal: str, tool: ToolSpec, run_id: str,
                    ttl_s: int) -> CredentialGrant: ...  # handle only; never the secret

class ApprovalService(Protocol):                       # Chapters 101, 103
    async def request(self, req: ApprovalRequest) -> str: ...           # returns id
    async def status(self, approval_id: str) -> ApprovalStatus: ...

class TraceSink(Protocol):                             # Chapter 102
    def emit(self, span: Span) -> None: ...            # non-blocking; buffered
    def audit(self, event: AuditEvent) -> None: ...    # durable before return

class RunStore(Protocol):                              # Chapter 98
    async def create(self, spec: RunSpec) -> RunRecord: ...
    async def checkpoint(self, state: RunState, events: list[Event], *,
                         effects: list[EffectRecord], enqueue: WorkItem | None,
                         expected_seq: int, lease: Lease) -> None: ...   # one transaction (§98.6)
    async def load(self, run_id: str) -> RunState: ...
    async def cancel_requested(self, run_id: str) -> str | None: ...     # §41.4
