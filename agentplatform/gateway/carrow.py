"""carrow.py: Carrow's gateway configuration (Chapters 96 and 97), assembled.

The catalogue, the illustrative price tables of section 96.3.1 (the same
round figures as section 10.4.2), each product's routes and fallback policy
(section 97.3.1), and the tenants' weights and floors (section 97.4.2).
`build()` returns a gateway on fake providers, ready for tests and scripts.
"""
from __future__ import annotations

from dataclasses import dataclass

from agentplatform.gateway.adapters import ProviderAAdapter, ProviderBAdapter, SelfHostedAdapter
from agentplatform.gateway.cache import PrefixMonitor, ResponseCache
from agentplatform.gateway.catalogue import Catalogue, entry, price
from agentplatform.gateway.fake import FakeProviders
from agentplatform.gateway.gateway import Gateway
from agentplatform.gateway.limiter import FairShare, LeaseCoordinator, Limiter, TenantShare
from agentplatform.gateway.routing import EvalRecords, ProviderHealth, Route, RouteTable
from agentplatform.gateway.usage import TicketBook, UsageLedger
from agentplatform.observe.spans import Tracer

A_LARGE, A_SMALL = "provider_a/large", "provider_a/small"
B_LARGE, SMALL = "provider_b/large", "self_hosted/small"

ENTRIES = [
    entry(A_LARGE, provider_model="a-large-2026-06-01", cache="explicit",
          supports=("tools", "parallel_tools", "json_schema", "reasoning", "streaming")),
    entry(A_SMALL, provider_model="a-small-2026-05-15", cache="explicit"),
    entry(B_LARGE, provider_model="b-large-2026-04-30", window=128_000, cache="automatic"),
    entry(SMALL, provider_model="small-instruct-v3", window=32_000, max_output=4096,
          supports=("tools", "json_schema", "streaming"), cache="none", family="self_hosted"),
]

PRICES = {   # dollars per million tokens: input, cached input, output (illustrative)
    "provider_a/large": [price("a-2026.01", "3", "0.30", "15")],
    "provider_a/small": [price("a-2026.01", "0.60", "0.06", "3")],
    "provider_b/large": [price("b-2026.01", "3", "0.30", "15")],
    "self_hosted/small": [price("sh-2026.01", "0.60", "0.06", "3")],
}

SHARES = {"sre": TenantShare(4, 0.20), "devprod-ask": TenantShare(3, 0.25),
          "security": TenantShare(1, 0.05), "devprod-maint": TenantShare(2, 0.10)}

TENANT = {"pager": "sre", "ask": "devprod-ask", "gatekeeper": "security",
          "maintainer": "devprod-maint"}


def routes() -> dict[str, dict[str | None, Route]]:
    """Section 97.3.1's table as route tables."""
    r = lambda hint, chain, **kw: Route(hint=hint, chain=chain,
                                       on_exhausted=kw.get("on_exhausted", "error"),
                                       pause_hints=frozenset(kw.get("pause", ())),
                                       deadline_s=kw.get("deadline", 60.0))
    return {
        # Maintainer: fall back for reads and search; pause before edits.
        "maintainer": {None: r("default", (A_LARGE, B_LARGE), pause={"edit"}, deadline=120),
                       "edit": r("edit", (A_LARGE, B_LARGE), pause={"edit"},
                                 on_exhausted="pause", deadline=120)},
        # Ask: fall back immediately; interactive, a short deadline.
        "ask": {None: r("default", (A_LARGE, B_LARGE), deadline=10),
                "rewrite": r("rewrite", (A_SMALL, SMALL), deadline=5)},
        # Pager: fall back immediately; evidence gathering on the small model.
        "pager": {None: r("default", (A_LARGE, B_LARGE), deadline=20),
                  "evidence_gathering": r("evidence_gathering", (SMALL, A_SMALL), deadline=20),
                  "summary": r("summary", (A_LARGE, B_LARGE), deadline=20)},
        # Gatekeeper: never falls back; pause and notify the approver.
        "gatekeeper": {None: r("default", (A_LARGE,), on_exhausted="pause", deadline=300)},
    }


@dataclass
class Assembled:
    gateway: Gateway
    providers: FakeProviders
    health: ProviderHealth
    limiter: Limiter
    coordinator: LeaseCoordinator
    usage: UsageLedger
    budgets: TicketBook
    monitor: PrefixMonitor
    tracer: Tracer
    evals: EvalRecords
    catalogue: Catalogue
    pages: list[str]


def build(*, tokens_per_min: int = 10_000_000, seed: int = 0, evaluated: bool = True,
          clock=None, health_kw: dict | None = None) -> Assembled:
    import time
    clock = clock or time.monotonic
    providers = FakeProviders(seed)
    adapters = {"provider_a": ProviderAAdapter(providers), "provider_b": ProviderBAdapter(providers),
                "self_hosted": SelfHostedAdapter(providers)}
    catalogue = Catalogue(ENTRIES, PRICES)
    evals = EvalRecords()
    if evaluated:
        for product, table in routes().items():
            for route in table.values():
                for m in route.chain:
                    evals.record(product, m, f"eval-{product}-{m}", passed=True)
    table = RouteTable(catalogue, evals)
    for product, rs in routes().items():
        table.load(product, rs)
    pages: list[str] = []
    health = ProviderHealth(clock=clock, page=pages.append, **(health_kw or {}))
    coordinator = LeaseCoordinator(clock=clock)
    for e in ENTRIES:
        coordinator.set_capacity(e.provider_model, tokens_per_min)
    limiter = Limiter("replica-1", coordinator, FairShare(SHARES), clock=clock)
    usage, budgets, monitor, tracer = UsageLedger(), TicketBook(), PrefixMonitor(), Tracer()
    usage.observers.append(monitor.observe)
    gw = Gateway(catalogue, table, adapters, limiter, health, budgets,
                 ResponseCache(adapters), usage, tracer, evals)
    return Assembled(gw, providers, health, limiter, coordinator, usage, budgets, monitor,
                     tracer, evals, catalogue, pages)
