"""cache.py: the two caches, and the alert that matters (section 97.5).

The provider's prefix cache is the valuable one, and the gateway does not
own it: it keeps requests byte-stable (adapters.py) and watches the hit rate
here (`PrefixMonitor`). The response cache returns a stored completion for an
identical request, and is used only for requests the kernel marks
cacheable: temperature zero and no tools with effects.
"""
from __future__ import annotations

import hashlib
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from agentplatform.gateway.adapters import ProviderAdapter, canonical
from agentplatform.gateway.catalogue import ModelEntry
from agentplatform.types import ModelRequest, ModelResponse


class ResponseCache:
    def __init__(self, adapters: dict[str, ProviderAdapter], *, ttl_s: float = 3600,
                 clock=time.monotonic, max_entries: int = 50_000):
        self.adapters, self.ttl_s, self.clock = adapters, ttl_s, clock
        self.max_entries = max_entries
        self._d: dict[str, tuple[float, ModelResponse]] = {}
        self.hits = self.misses = 0

    def key(self, req: ModelRequest, entry: ModelEntry, ctx) -> str:
        """The tenant, the pinned model, the full encoded request, and, for
        content that depends on who asks, the principal (section 73.6's rule)."""
        body = self.adapters[entry.provider].encode(entry, req)
        who = ctx.principal.encode() if req.permission_scoped else b""
        # The tenant is in every cache key (section 101.8), the principal where
        # content depends on who asks.
        return hashlib.sha256(ctx.tenant.encode() + b"\0" + entry.provider_model.encode()
                              + b"\0" + body + b"\0" + who).hexdigest()

    @staticmethod
    def eligible(req: ModelRequest) -> bool:
        return req.cacheable and req.temperature == 0

    async def get(self, req: ModelRequest, entry: ModelEntry, ctx) -> ModelResponse | None:
        if not self.eligible(req):
            return None
        k = self.key(req, entry, ctx)
        hit = self._d.get(k)
        if hit and self.clock() - hit[0] < self.ttl_s:
            self.hits += 1
            return ModelResponse(**{**hit[1].__dict__, "from_cache": True})
        self.misses += 1
        return None

    async def put(self, req: ModelRequest, entry: ModelEntry, ctx, resp: ModelResponse) -> None:
        if not self.eligible(req) or resp.stop_reason not in ("stop", "tool_calls"):
            return
        if len(self._d) >= self.max_entries:
            self._d.pop(next(iter(self._d)))           # oldest first
        self._d[self.key(req, entry, ctx)] = (self.clock(), resp)


@dataclass(frozen=True)
class CacheAlert:
    product: str
    model_id: str
    window_start: float
    share: float
    baseline: float


class PrefixMonitor:
    """Cached-token share per product and model, in five-minute windows,
    against the trailing week's share. An alert when the current window is
    more than `drop` below the baseline (section 97.5)."""

    def __init__(self, *, window_s: float = 300, baseline_s: float = 7 * 86400,
                 drop: float = 0.15, min_tokens: int = 50_000):
        self.window_s, self.baseline_s, self.drop, self.min_tokens = (window_s, baseline_s,
                                                                      drop, min_tokens)
        # (product, model) -> deque of [window_start, input, cached]
        self._w: dict[tuple[str, str], deque] = defaultdict(deque)
        self.alerts: list[CacheAlert] = []

    def record(self, product: str, model_id: str, input_tokens: int, cached: int,
               at: float) -> CacheAlert | None:
        q = self._w[(product, model_id)]
        start = at - at % self.window_s
        if q and q[-1][0] == start:
            q[-1][1] += input_tokens
            q[-1][2] += cached
        else:
            if q:
                alert = self._check(product, model_id, q[-1], q)    # a window just closed
                q.append([start, input_tokens, cached])
                self._trim(q, at)
                return alert
            q.append([start, input_tokens, cached])
        return None

    def _trim(self, q: deque, at: float) -> None:
        while q and q[0][0] < at - self.baseline_s - self.window_s:
            q.popleft()

    def baseline(self, q, before: float) -> float | None:
        prior = [w for w in q if w[0] < before]
        tokens = sum(w[1] for w in prior)
        return sum(w[2] for w in prior) / tokens if tokens else None

    def _check(self, product, model_id, window, q) -> CacheAlert | None:
        start, tokens, cached = window
        if tokens < self.min_tokens:
            return None
        base = self.baseline(q, start)
        share = cached / tokens
        if base is not None and share < base - self.drop:
            alert = CacheAlert(product, model_id, start, share, base)
            self.alerts.append(alert)
            return alert
        return None

    def observe(self, rec) -> CacheAlert | None:
        """A usage-ledger observer: one record, into its window."""
        return self.record(rec.product, rec.model_id, rec.input_tokens,
                           rec.cached_input_tokens, rec.at.timestamp())

    def flush(self, product: str, model_id: str) -> CacheAlert | None:
        """Check the current, still-open window (for tests and shutdown)."""
        q = self._w[(product, model_id)]
        return self._check(product, model_id, q[-1], q) if q else None


def divergence(a: bytes, b: bytes) -> int | None:
    """Where two encodings first differ: section 97.5.1's trace comparison."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def segment_hashes(adapter: ProviderAdapter, entry: ModelEntry, req: ModelRequest) -> dict:
    """Per-segment hashes as the traces log them (section 71.1.1): the system
    prompt, the tool definitions, and each prefix message."""
    body = adapter.body(entry, req)
    h = lambda x: hashlib.sha256(canonical(x)).hexdigest()[:12]
    out = {"system": h(body.get("system", "")), "tools": h(body.get("tools", []))}
    for i, m in enumerate(body.get("messages", [])[: req.prefix_end]):
        out[f"message.{i}"] = h(m)
    return out
