"""pipeline.py: spans from every plane to one store, and the audit path (102.1).

Collectors take spans from the services, redact what looks like a secret,
buffer them (up to a limit, dropping the oldest and counting the drops when
the store is away), and export batches to the span store: one wide table,
partitioned by day, ordered by tenant, product, run and start time. Prompt
content is stored once per segment, by hash, with a reference count, so it
grows with run length and not with its square. `PlatformSink` is section
96.5.1's `TraceSink`: `emit` never blocks; `audit` is durable before it returns.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from agentplatform.observe.spans import Link, Span, Tracer
from agentplatform.types import TraceContext

SPANS = """
CREATE TABLE IF NOT EXISTS spans (
    day TEXT NOT NULL, tenant TEXT NOT NULL, product TEXT NOT NULL, config_id TEXT NOT NULL,
    trace_id TEXT NOT NULL, span_id TEXT NOT NULL, parent_id TEXT, run_id TEXT NOT NULL,
    step INTEGER, kind TEXT NOT NULL, name TEXT NOT NULL, started_at REAL NOT NULL,
    ended_at REAL, duration_ms REAL, status TEXT NOT NULL, outcome TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
    tool TEXT, tool_version TEXT, model_id TEXT, served_by TEXT, payload_ref TEXT,
    attributes TEXT
);
CREATE INDEX IF NOT EXISTS spans_order ON spans (tenant, product, run_id, started_at);
CREATE TABLE IF NOT EXISTS segments (sha TEXT PRIMARY KEY, text TEXT, refs INTEGER);
"""

SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{16,}|Bearer\s+[A-Za-z0-9._\-]{20,}|AKIA[0-9A-Z]{16})")


@dataclass(frozen=True)
class AuditEvent:
    kind: str
    product: str
    fields: dict = field(default_factory=dict)


class SpanStore:
    def __init__(self, path: str = ":memory:", clock=time.time):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.executescript(SPANS)
        self.lock = threading.Lock()
        self.available = True
        self.clock = clock
        self.holds: set[str] = set()            # runs under legal hold or in an open incident

    def write(self, rows: list[dict]) -> None:
        if not self.available:
            raise sqlite3.OperationalError("trace store unavailable")
        cols = ["day", "tenant", "product", "config_id", "trace_id", "span_id", "parent_id",
                "run_id", "step", "kind", "name", "started_at", "ended_at", "duration_ms",
                "status", "outcome", "input_tokens", "output_tokens", "cached_tokens", "tool",
                "tool_version", "model_id", "served_by", "payload_ref", "attributes"]
        with self.lock:
            self.db.executemany(f"INSERT INTO spans VALUES ({','.join('?' * len(cols))})",
                                [[r.get(c) for c in cols] for r in rows])

    def trace(self, run_id: str) -> list[dict]:
        with self.lock:
            cur = self.db.execute("SELECT * FROM spans WHERE run_id=? ORDER BY started_at", (run_id,))
            names = [d[0] for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]

    # -- content, by segment (section 102.1.1) --------------------------------------------
    def put_segments(self, texts: list[str]) -> str:
        """Store each segment once; return the step's hash list."""
        hashes = []
        with self.lock:
            for t in texts:
                h = hashlib.sha256(t.encode()).hexdigest()[:16]
                if self.db.execute("UPDATE segments SET refs=refs+1 WHERE sha=?", (h,)).rowcount == 0:
                    self.db.execute("INSERT INTO segments VALUES (?,?,1)", (h, t))
                hashes.append(h)
        return json.dumps(hashes)

    def segment_bytes(self) -> int:
        return self.db.execute("SELECT COALESCE(SUM(LENGTH(text)),0) FROM segments").fetchone()[0]

    # -- retention (section 102.1.2) ---------------------------------------------------------
    def expire(self, *, older_than_s: float = 30 * 86400) -> int:
        cutoff = self.clock() - older_than_s
        with self.lock:
            rows = self.db.execute("SELECT rowid, run_id, payload_ref FROM spans WHERE started_at<?",
                                   (cutoff,)).fetchall()
            gone = 0
            for rowid, run_id, ref in rows:
                if run_id in self.holds:
                    continue
                for h in json.loads(ref or "[]"):
                    self.db.execute("UPDATE segments SET refs=refs-1 WHERE sha=?", (h,))
                self.db.execute("DELETE FROM spans WHERE rowid=?", (rowid,))
                gone += 1
            self.db.execute("DELETE FROM segments WHERE refs<=0")
        return gone


class Collector:
    """The sidecar: redact, buffer, export in batches. The buffer survives a
    store outage up to its limit; past it the oldest spans go, counted."""

    def __init__(self, store: SpanStore, *, limit: int = 100_000, config_id: str = "",
                 batch: int = 500):
        self.store, self.limit, self.config_id, self.batch = store, limit, config_id, batch
        self.buffer: deque[dict] = deque()
        self.dropped = 0

    def take(self, span: Span) -> None:
        row = row_for(span, self.config_id)
        row["attributes"] = SECRET.sub("[REDACTED]", row["attributes"] or "")
        if len(self.buffer) >= self.limit:
            self.buffer.popleft()
            self.dropped += 1
        self.buffer.append(row)

    def export(self) -> int:
        sent = 0
        while self.buffer:
            chunk = [self.buffer[i] for i in range(min(self.batch, len(self.buffer)))]
            try:
                self.store.write(chunk)
            except sqlite3.Error:
                return sent                       # keep buffering; try again later
            for _ in chunk:
                self.buffer.popleft()
            sent += len(chunk)
        return sent


def row_for(s: Span, config_id: str) -> dict:
    a = dict(s.attributes)
    kind = s.kind or s.name.split(".")[0]
    return {"day": datetime.fromtimestamp(s.started_at or time.time(), timezone.utc).date().isoformat(),
            "tenant": s.tenant, "product": s.product, "config_id": a.pop("config_id", config_id),
            "trace_id": s.trace_id, "span_id": s.span_id, "parent_id": s.parent_id,
            "run_id": s.run_id, "step": s.step, "kind": kind, "name": s.name,
            "started_at": s.started_at, "ended_at": (s.started_at or 0) + s.duration_ms / 1000,
            "duration_ms": s.duration_ms, "status": "error" if s.error else "ok",
            "outcome": a.pop("outcome", None), "input_tokens": a.pop("input_tokens", None),
            "output_tokens": a.pop("output_tokens", None), "cached_tokens": a.pop("cached_tokens", None),
            "tool": a.pop("tool", None), "tool_version": a.pop("version", None),
            "model_id": a.pop("model_id", None), "served_by": a.pop("served_by", None),
            "payload_ref": a.pop("payload_ref", None),
            "attributes": json.dumps({**a, "links": [l.__dict__ for l in s.links],
                                      "events": s.events}, default=str)}


class PlatformSink:
    """Section 96.5.1's TraceSink. Spans are buffered; audit events are not."""

    def __init__(self, collector: Collector, audit):
        self.collector, self.audit_log = collector, audit

    def emit(self, span: Span) -> None:
        try:
            self.collector.take(span)
        except Exception:
            pass                                  # a lost span is a debugging gap, never a failure

    def audit(self, event: AuditEvent) -> None:
        self.audit_log.append(event.kind, product=event.product, **event.fields)


def resume_trace(ctx: RunContext, tracer) -> TraceContext:
    rs = ctx.state
    parent = TraceContext(trace_id=rs.trace_id, span_id=rs.last_step_span_id)
    span = tracer.start_span("run.resume", parent=parent,
                             links=[Link(rs.suspend_span_id,
                                         {"waited_on": rs.resume.kind,
                                          "waited_s": rs.suspended_for()})],
                             attributes={"worker": ctx.lease.worker_id,
                                         "reclaims": rs.reclaims})
    return span.context
