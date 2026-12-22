"""spans.py: the tracer every plane holds (Chapter 71's schema, section 102.1).

A span is opened with `tracer.span(name, parent_trace, **attributes)` and
closed by the `with` block. It records its duration, attributes set while it
ran, events (`span.event("fallback", ...)`), and an error if the block raised.
`emit` is non-blocking: spans go to a buffer the trace pipeline drains
(Chapter 102). Losing a span is a gap in debugging, never a failed run.
"""
from __future__ import annotations

import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from agentplatform.types import TraceContext


@dataclass(frozen=True)
class Link:
    """A pointer from one span to another that is not its parent (section 71.3)."""
    span_id: str
    attributes: dict = field(default_factory=dict)


def span_id_for(trace_id: str, seq: int) -> str:
    """Deterministic span ids for a run's transitions: a resumed run can name
    the span of the step it suspended at without storing anything new."""
    import hashlib
    return hashlib.sha256(f"{trace_id}:{seq}".encode()).hexdigest()[:16]


@dataclass
class Span:
    name: str
    trace_id: str
    span_id: str
    parent_id: str | None
    started_at: float
    duration_ms: float = 0.0
    tenant: str = ""
    product: str = ""
    run_id: str = ""
    step: int | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[tuple[str, dict]] = field(default_factory=list)
    error: str | None = None
    links: list[Link] = field(default_factory=list)
    kind: str = ""

    def set(self, **attrs) -> None:
        self.attributes.update(attrs)

    def event(self, name: str, **attrs) -> None:
        self.events.append((name, attrs))

    @property
    def context(self) -> TraceContext:
        return TraceContext(self.trace_id, self.span_id)


class Tracer:
    """Spans into a bounded buffer. When the buffer is full the oldest span
    is dropped and counted: tracing must never block or fail a run
    (section 96.4.3, the trace pipeline row)."""

    def __init__(self, capacity: int = 100_000, clock=time.time):
        self.buffer: deque[Span] = deque(maxlen=capacity)
        self.dropped = 0
        self.clock = clock

    def emit(self, span: Span) -> None:
        if len(self.buffer) == self.buffer.maxlen:
            self.dropped += 1
        self.buffer.append(span)

    @contextmanager
    def span(self, name: str, parent: TraceContext | None = None, **attrs):
        parent = parent or TraceContext.new()
        child = parent.child()
        s = Span(name=name, trace_id=parent.trace_id, span_id=child.span_id,
                 parent_id=parent.span_id, started_at=self.clock(),
                 tenant=attrs.pop("tenant", ""), product=attrs.pop("product", ""),
                 run_id=attrs.pop("run_id", ""), step=attrs.pop("step", None),
                 attributes=dict(attrs))
        t0 = time.perf_counter()
        try:
            yield s
        except BaseException as e:
            s.error = type(e).__name__
            raise
        finally:
            s.duration_ms = (time.perf_counter() - t0) * 1000
            self.emit(s)

    def start_span(self, name: str, *, parent: TraceContext, links=(), attributes=None,
                   kind: str = "") -> Span:
        """An explicit span, for code that is not one `with` block (section 102.1.3)."""
        s = Span(name=name, trace_id=parent.trace_id, span_id=parent.child().span_id,
                 parent_id=parent.span_id, started_at=self.clock(),
                 attributes=dict(attributes or {}), links=list(links), kind=kind)
        self.emit(s)
        return s

    def drain(self, n: int | None = None) -> list[Span]:
        out = []
        while self.buffer and (n is None or len(out) < n):
            out.append(self.buffer.popleft())
        return out

    def named(self, name: str) -> list[Span]:
        return [s for s in self.buffer if s.name == name]
