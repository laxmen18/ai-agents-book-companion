"""executor.py: one tool call through the plane (sections 99.3, 99.6).

`execute` validates the arguments against the pinned spec, takes a fresh
sandbox, lets its supervisor exchange the grant handle for a configured
client, runs the handler behind the egress proxy, validates and caps the
output, redacts anything that looks like a credential, and destroys the
sandbox, whatever happened. `ToolPlaneService` is the plane as the kernel
sees it (section 96.5.1's `ToolPlane`), plus the two questions Chapter 41's
waves ask of it.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from time import monotonic

from contract import RUNTIME_SUPPLIED, violations  # section 44.3: the schema is the validator
from durable import UNKNOWN, Effect
from agentplatform.tools.registry import Registry, ToolNotVisible
from agentplatform.tools.sandbox import SandboxTimeout, SandboxViolation
from agentplatform.tools.spec import Output, ToolResult, ToolSpec

INLINE_LIMIT = 64 * 1024

# Strings that look like credentials (section 64.4): provider-style keys,
# bearer tokens, private-key blocks, cloud access keys, password fields.
SECRET_PATTERNS = [
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(\"?(password|passwd|secret|api_key|apikey|token)\"?\s*[:=]\s*\"?)(?!\[REDACTED\])([^\s\",}]{6,})"),
]


class InvalidArguments(Exception):
    def __init__(self, spec: ToolSpec, problems: list[str]):
        super().__init__(f"{spec.name}: " + "; ".join(problems))
        self.spec, self.problems = spec, problems


def validate_input(spec: ToolSpec, args: dict) -> dict:
    """Model-readable errors (section 23.1): what is wrong, by name. Arguments
    the runtime supplies (the idempotency key) are not the model's to get wrong."""
    problems = violations(spec.input_schema,
                          {k: v for k, v in args.items() if k not in RUNTIME_SUPPLIED})
    if problems:
        raise InvalidArguments(spec, problems)
    return dict(args)


def validate_output(spec: ToolSpec, raw) -> Output:
    if spec.output_schema.get("type") == "object" and not isinstance(raw, dict):
        raise ValueError(f"{spec.name} returned {type(raw).__name__}, not an object")
    if isinstance(raw, dict) and (problems := violations(spec.output_schema, raw)):
        raise ValueError(f"{spec.name} output: " + "; ".join(problems))
    text = raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True)
    return Output(value=raw, size=len(text.encode()))


def redact_secrets(out: Output) -> tuple[Output, list[str]]:
    text = out.value if isinstance(out.value, str) else json.dumps(out.value, sort_keys=True)
    found: list[str] = []

    def mark(kind):
        def sub(m):
            found.append(kind)
            if m.re.groups >= 3:                          # keep the field name, drop the value
                return m.group(1) + "[REDACTED]"
            return "[REDACTED]"
        return sub
    for i, pat in enumerate(SECRET_PATTERNS):
        text = pat.sub(mark(f"pattern-{i}"), text)
    if not found:
        return out, []
    value = text if isinstance(out.value, str) else json.loads(text)
    return Output(value=value, size=len(text.encode())), found


async def spill_if_large(out: Output, blobs, *, limit: int) -> Output:
    if out.size <= limit:
        return out
    text = out.text()
    handle = blobs.put(text)
    return Output(handle=f"blob:{handle}", size=out.size, preview=text[:200])


class Blobs:
    """Object storage, by content hash (section 30.5.3)."""

    def __init__(self):
        self.d: dict[str, str] = {}

    def put(self, text: str) -> str:
        import hashlib
        h = hashlib.sha256(text.encode()).hexdigest()[:24]
        self.d[h] = text
        return h

    def get(self, handle: str) -> str:
        return self.d[handle.removeprefix("blob:")]


@dataclass
class ToolMetrics:
    """Section 99.6's dashboard, per tool and version."""
    calls: deque = field(default_factory=lambda: deque(maxlen=10_000))  # (at, ms, ok, class, bytes)
    invalid: int = 0
    redactions: int = 0
    timeouts: int = 0


class Metrics:
    def __init__(self):
        self.by_tool: dict[str, ToolMetrics] = defaultdict(ToolMetrics)

    def observe(self, spec: ToolSpec, out: Output, started: float, *, ok=True,
                error_class: str | None = None, redactions: int = 0) -> None:
        m = self.by_tool[spec.ref]
        m.calls.append((monotonic(), int((monotonic() - started) * 1000), ok, error_class,
                        out.size if out else 0))
        m.redactions += redactions

    def invalid_call(self, spec: ToolSpec) -> None:
        self.by_tool[spec.ref].invalid += 1

    def summary(self, ref: str) -> dict:
        m = self.by_tool[ref]
        n = len(m.calls) + m.invalid
        lat = sorted(c[1] for c in m.calls)
        p = lambda q: lat[min(len(lat) - 1, int(q * len(lat)))] if lat else 0
        return {"calls": n, "errors": sum(1 for c in m.calls if not c[2]) / max(n, 1),
                "invalid": m.invalid / max(n, 1), "p50_ms": p(0.5), "p95_ms": p(0.95),
                "timeouts": m.timeouts, "redactions": m.redactions}


class ToolBreakers:
    """Per-tool circuit breakers (section 99.6): while open, the tool is left
    out of new runs' selections, and calls from existing runs return an
    immediate `unavailable` the model can plan around."""

    def __init__(self, threshold: float = 0.5, min_calls: int = 10, cooldown_s: float = 30.0,
                 clock=monotonic):
        self.threshold, self.min_calls, self.cooldown_s, self.clock = (threshold, min_calls,
                                                                        cooldown_s, clock)
        self.recent: dict[str, deque] = defaultdict(lambda: deque(maxlen=50))
        self.opened: dict[str, float] = {}

    def record(self, name: str, ok: bool) -> None:
        q = self.recent[name]
        q.append(ok)
        if len(q) >= self.min_calls and q.count(False) / len(q) >= self.threshold:
            self.opened[name] = self.clock()
        if ok and name in self.opened:
            del self.opened[name]

    def is_open(self, name: str) -> bool:
        t = self.opened.get(name)
        return t is not None and self.clock() - t < self.cooldown_s


class Executor:
    def __init__(self, registry: Registry, pools, proxy, blobs, tracer, metrics=None,
                 breakers=None, inline_limit: int = INLINE_LIMIT):
        self.registry, self.pools, self.proxy, self.blobs = registry, pools, proxy, blobs
        self.tracer, self.metrics = tracer, metrics or Metrics()
        self.breakers = breakers or ToolBreakers()
        self.inline_limit = inline_limit

    async def execute(self, call: ToolCall, grant: CredentialGrant,
                      ctx: CallContext) -> ToolResult:
        spec = self.registry.pinned_for_run(ctx.run_id, call.name)
        args = validate_input(spec, call.arguments)          # §23.1; model-readable errors
        started = monotonic()
        with self.tracer.span("tool.execute", ctx.trace, tool=spec.name,
                              version=spec.version, effect=spec.effect.klass) as span:
            box = await self.pools.acquire(spec.image, spec.sandbox)
            try:
                raw = await box.invoke(args, grant=grant.handle,
                                       egress=self.proxy.policy_for(spec, ctx),
                                       timeout=spec.max_duration_s,
                                       cancel=ctx.cancel_scope)
            except SandboxTimeout:
                return ToolResult.error(spec, "timeout", retryable=spec.idempotency != "none")
            finally:
                await self.pools.destroy(box)                  # never reused
            out = validate_output(spec, raw)
            out, redactions = redact_secrets(out)
            out = await spill_if_large(out, self.blobs, limit=self.inline_limit)
            span.set(ms=int((monotonic() - started) * 1000), bytes=out.size,
                     redactions=len(redactions))
            self.metrics.observe(spec, out, started)           # §99.6
            return ToolResult.ok(spec, out, redactions=redactions)
