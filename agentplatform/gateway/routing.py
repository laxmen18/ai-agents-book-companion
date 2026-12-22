"""routing.py: which model serves a step, and what happens when it cannot (97.3).

Two rules make fallback safe. A model may appear as a fallback only if the
product's evaluation passed on it; the route table refuses to load
otherwise, and `resolve` skips any whose record was later withdrawn. And
every response says what served it. Circuit breakers are per provider
model, not per provider (section 43.4).
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Literal

from agentplatform.gateway.catalogue import Catalogue, ModelEntry
from agentplatform.gateway.errors import POLICY, PauseRequested, RouteRejected


@dataclass(frozen=True)
class Route:
    hint: str
    chain: tuple[str, ...]           # model ids, primary first
    on_exhausted: Literal["error", "pause"]
    pause_hints: frozenset[str]      # hints that pause instead of falling back
    deadline_s: float                # overall, across retries and fallbacks


class EvalRecords:
    """Which models each product's evaluation suite has passed on (section 102.5)."""

    def __init__(self):
        self._passed: dict[tuple[str, str], str] = {}      # (product, model) -> record id

    def record(self, product: str, model_id: str, record_id: str, passed: bool) -> None:
        if passed:
            self._passed[(product, model_id)] = record_id
        else:
            self._passed.pop((product, model_id), None)

    def passed(self, product: str, model_id: str) -> bool:
        return (product, model_id) in self._passed


@dataclass
class _Breaker:
    outcomes: deque = field(default_factory=lambda: deque(maxlen=50))
    opened_at: float | None = None
    probing: bool = False


class ProviderHealth:
    """A breaker per (provider, provider model). It opens when, over the last
    `window` calls that count against health, at least `min_calls` were seen
    and the failure share reached `threshold`; after `cooldown_s` one
    half-open probe is let through, and its outcome closes or reopens it."""

    def __init__(self, *, threshold: float = 0.5, min_calls: int = 10, window: int = 50,
                 cooldown_s: float = 60.0, clock: Callable[[], float] = time.monotonic,
                 page: Callable[[str], None] | None = None):
        self.threshold, self.min_calls, self.window = threshold, min_calls, window
        self.cooldown_s, self.clock, self.page = cooldown_s, clock, page
        self._b: dict[tuple[str, str], _Breaker] = {}
        self.transitions: list[tuple[float, str, str]] = []   # (at, model, "open"/"closed")

    def _get(self, provider: str, model: str) -> _Breaker:
        return self._b.setdefault((provider, model), _Breaker(deque(maxlen=self.window)))

    def circuit_open(self, provider: str, provider_model: str) -> bool:
        b = self._get(provider, provider_model)
        if b.opened_at is None:
            return False
        if self.clock() - b.opened_at >= self.cooldown_s and not b.probing:
            b.probing = True                  # half-open: this caller is the probe
            return False
        return True

    def record_success(self, entry: ModelEntry) -> None:
        b = self._get(entry.provider, entry.provider_model)
        b.outcomes.append(True)
        if b.opened_at is not None:
            b.opened_at, b.probing = None, False
            b.outcomes.clear()
            self.transitions.append((self.clock(), entry.provider_model, "closed"))

    def record_failure(self, entry: ModelEntry, error_class: str) -> None:
        if error_class == "auth" and self.page:
            self.page(f"auth failure on {entry.provider}: key revoked or invalid")
        if not POLICY[error_class].counts_against_health:
            return
        b = self._get(entry.provider, entry.provider_model)
        b.outcomes.append(False)
        if b.probing:                         # the half-open probe failed
            b.opened_at, b.probing = self.clock(), False
            return
        failures = b.outcomes.count(False)
        if (b.opened_at is None and len(b.outcomes) >= self.min_calls
                and failures / len(b.outcomes) >= self.threshold) or error_class == "auth":
            b.opened_at = self.clock()
            self.transitions.append((b.opened_at, entry.provider_model, "open"))

    def force_open(self, entry: ModelEntry) -> None:
        """For operators and tests: take a model out of rotation now."""
        self._get(entry.provider, entry.provider_model).opened_at = self.clock()


def resolve(route: Route, catalogue: Catalogue, health: ProviderHealth,
            evals: EvalRecords, product: str) -> list[ModelEntry]:
    usable = []
    for i, model_id in enumerate(route.chain):
        entry = catalogue[model_id]
        if i > 0 and not evals.passed(product, model_id):
            continue                                  # never an unevaluated fallback
        if health.circuit_open(entry.provider, entry.provider_model):
            continue                                  # §43.4
        usable.append(entry)
    if usable and usable[0].id != route.chain[0] and route.hint in route.pause_hints:
        raise PauseRequested(reason="primary unavailable; product prefers to wait")
    return usable


class RouteTable:
    """Routes per product, keyed by route hint, loaded from product configuration.
    `None` as a hint means the product's default route."""

    def __init__(self, catalogue: Catalogue, evals: EvalRecords):
        self.catalogue, self.evals = catalogue, evals
        self._routes: dict[tuple[str, str | None], Route] = {}

    def load(self, product: str, routes: dict[str | None, Route]) -> None:
        """All or nothing: one bad route rejects the product's whole table."""
        for hint, route in routes.items():
            for i, model_id in enumerate(route.chain):
                if model_id not in self.catalogue:
                    raise RouteRejected(f"{product}/{hint}: unknown model {model_id!r}")
                if i > 0 and not self.evals.passed(product, model_id):
                    raise RouteRejected(f"{product}/{hint}: fallback {model_id!r} has no "
                                        "passing evaluation record (section 97.3)")
        for hint, route in routes.items():
            self._routes[(product, hint)] = route

    def get(self, product: str, hint: str | None) -> Route:
        route = self._routes.get((product, hint)) or self._routes.get((product, None))
        if route is None:
            raise KeyError(f"no route for {product}/{hint}")
        return route
