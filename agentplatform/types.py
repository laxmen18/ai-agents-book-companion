"""Value types that cross plane boundaries (section 96.5.1).

`ToolCall` and `Message` are Chapter 9's, carried forward unchanged. The rest
are new in Part XIX and deliberately plain: frozen dataclasses that can be
written to a store, put on a queue, or compared in a test.
"""
from __future__ import annotations

import dataclasses
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from model import Message, ToolCall            # Chapter 9

__all__ = ["Message", "ToolCall", "TraceContext", "Usage", "ModelRequest",
           "ModelResponse", "Delta", "CostEstimate", "utcnow"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class TraceContext:
    """W3C trace context (section 71.2): the ids a span needs to find its parent."""
    trace_id: str
    span_id: str

    @staticmethod
    def new() -> "TraceContext":
        return TraceContext(secrets.token_hex(16), secrets.token_hex(8))

    def child(self) -> "TraceContext":
        return TraceContext(self.trace_id, secrets.token_hex(8))

    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-01"


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0              # all input, cached included
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0          # section 8.4.3: billed even when not shown


@dataclass(frozen=True)
class ModelRequest:
    """What the kernel asks the gateway for. `prefix_end` is the number of
    leading messages the context assembler marked as the stable prefix
    (section 30.7); the adapter must encode them byte-stably."""
    messages: tuple[Message, ...]
    tools: tuple[dict, ...] = ()
    max_output: int = 1024
    temperature: float = 1.0
    parallel_tools: bool = False
    json_schema: dict | None = None
    reasoning: bool = False
    prefix_end: int = 0
    cacheable: bool = False            # response cache: the kernel decides (section 97.5)
    permission_scoped: bool = False    # content depends on who asks: key includes principal

    def needs(self) -> frozenset[str]:
        """The catalogue features this request uses (checked before sending)."""
        want = set()
        if self.tools:
            want.add("tools")
        if self.parallel_tools:
            want.add("parallel_tools")
        if self.json_schema is not None:
            want.add("json_schema")
        if self.reasoning:
            want.add("reasoning")
        return frozenset(want)


@dataclass(frozen=True)
class ModelResponse:
    message: Message
    stop_reason: str
    usage: Usage
    latency_ms: int = 0
    ttft_ms: int | None = None
    completed_at: datetime = field(default_factory=utcnow)
    attempt: int = 1
    served_by: str = ""                # pinned provider model (section 76.3)
    model_id: str = ""                 # platform name
    fallback_depth: int = 0
    from_cache: bool = False

    def with_provenance(self, *, served_by: str, model_id: str,
                        fallback_depth: int) -> "ModelResponse":
        return dataclasses.replace(self, served_by=served_by, model_id=model_id,
                                   fallback_depth=fallback_depth)


@dataclass(frozen=True)
class Delta:
    """One piece of a streamed answer."""
    text: str = ""
    tool_call: ToolCall | None = None
    done: bool = False
    response: ModelResponse | None = None      # on the last delta only


@dataclass(frozen=True)
class CostEstimate:
    usd: Decimal
    input_tokens: int
    output_tokens: int


Outcome = Literal["ok", "rate_limited", "overloaded", "server_error", "timeout",
                  "invalid_request", "content_refused", "auth"]


def jsonable(obj: Any) -> Any:
    """Dataclasses, decimals and datetimes as JSON-friendly values (for stores)."""
    if dataclasses.is_dataclass(obj):
        return {f.name: jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, (list, tuple)):
        return [jsonable(x) for x in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(jsonable(x) for x in obj)
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj
