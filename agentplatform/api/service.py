"""service.py: the run service, where a request becomes a run (section 103.1.1).

Each step of `create` belongs to a plane an earlier chapter built: identity
(101.1), the kill switch (103.3.1), the rollout controller's choice of
release (104.5), the estimator and the budgets at admission (98.4), trigger
classification into the untrusted scope (99.4), the run token (101.1.1), and
the store's create-and-enqueue in one transaction (98.6). Refusals are
specific: which budget, and when it resets; or that the product is halted.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from agentplatform.kernel.budget import BudgetStack, Level, admit_run
from agentplatform.kernel.runs import RunSpec
from agentplatform.security.identity import AuthError, RunTokens, Signer


@dataclass(frozen=True)
class CreateRequest:
    agent: str
    input: dict
    principal: str                       # the edge's signed statement of who asked
    trigger: dict = field(default_factory=lambda: {"kind": "api", "untrusted": False})
    webhook: str | None = None


@dataclass(frozen=True)
class Admission:
    ok: bool
    run: dict | None = None
    problem: dict | None = None

    @classmethod
    def accepted(cls, run: dict) -> "Admission":
        return cls(True, run)

    @classmethod
    def refused(cls, problem_type: str, *, status: int, retry_after: float | None = None):
        p = {"type": problem_type, "status": status}
        if retry_after is not None:
            p["retry_after"] = retry_after
        return cls(False, None, p)


@dataclass(frozen=True)
class Principal:
    id: str


class Identity:
    """Verifies the edge's signature on the principal; signs run tokens."""

    def __init__(self, edge_key: bytes | None = None):
        self.edge = Signer(edge_key)
        self.tokens = RunTokens()

    def sign_principal(self, principal: str) -> str:       # done by the edge
        return self.edge.sign({"sub": principal, "exp": time.time() + 60})

    def verify(self, signed: str) -> Principal:
        c = self.edge.verify(signed)
        if c["exp"] < time.time():
            raise AuthError("stale principal assertion")
        return Principal(c["sub"])

    def sign_run_token(self, run: RunSpec) -> str:
        return self.tokens.issue(run.run_id, run.principal, run.agent, run.tenant)


@dataclass(frozen=True)
class Product:
    name: str
    tenant: str


class Configs:
    def __init__(self, products: dict[str, Product], releases: dict[tuple[str, str], Any]):
        self.products, self.releases = products, releases

    def product(self, name: str) -> Product:
        if name not in self.products:
            raise KeyError(f"no agent named {name!r}")
        return self.products[name]

    def load(self, name: str, release: str):
        return self.releases[(name, release)]


class Rollouts:
    """Which release a principal gets: the canary's share at random, decided
    once per principal so that one user sees one version (section 104.5)."""

    def __init__(self, current: dict[str, str]):
        self.current = dict(current)
        self.canary: dict[str, tuple[str, float]] = {}
        self._sticky: dict[tuple[str, str], str] = {}

    def release_for(self, product: str, principal) -> str:
        key = (product, principal.id)
        if key not in self._sticky:
            rel = self.current[product]
            if product in self.canary:
                canary, share = self.canary[product]
                if random.Random(f"{product}:{principal.id}").random() < share:
                    rel = canary
            self._sticky[key] = rel
        return self._sticky[key]


class Estimator:
    def run_cost(self, cfg, input: dict) -> Decimal:
        """A run's expected cost for admission: a fifth of its run budget,
        the planning figure of section 72.6.1."""
        return Decimal(str(cfg.budgets.run_usd)) / 5


@dataclass(frozen=True)
class Verdict:
    ok: bool
    stack: BudgetStack | None = None
    problem_type: str = ""
    resets_at: float | None = None


class AdmissionBudgets:
    """Tenant and product daily spend, checked before a run exists (98.4)."""

    def __init__(self, stacks: dict[str, BudgetStack], product_daily: dict[str, float],
                 clock=time.time):
        self.stacks, self.product_daily, self.clock = stacks, product_daily, clock
        self.product_spent: dict[str, float] = {}

    def _resets(self) -> float:
        now = self.clock()
        return now - now % 86400 + 86400

    async def admit(self, tenant: str, product: str, estimate: Decimal) -> Verdict:
        stack = self.stacks[tenant]
        if stack.levels[1].remaining() < float(estimate):
            return Verdict(False, problem_type="budget/tenant-daily", resets_at=self._resets())
        left = self.product_daily[product] - self.product_spent.get(product, 0.0)
        if left < float(estimate):
            return Verdict(False, problem_type="budget/product-daily", resets_at=self._resets())
        return Verdict(True, stack.child(Level("product", left)))


@dataclass(frozen=True)
class Trigger:
    kind: str
    untrusted: bool


class Triggers:
    ALWAYS_UNTRUSTED = {"inbound_email", "public_form", "web_fetch"}

    def classify(self, trigger: dict) -> Trigger:
        """The client's flag, except that known untrusted sources are untrusted
        whatever the client says (section 103.1)."""
        kind = trigger.get("kind", "api")
        return Trigger(kind, bool(trigger.get("untrusted")) or kind in self.ALWAYS_UNTRUSTED)


class Changes:
    def __init__(self):
        self.started: list[tuple[str, str]] = []

    def note_run_started(self, run_id: str, release: str) -> None:
        self.started.append((run_id, release))


@dataclass
class Deps:
    identity: Identity
    configs: Configs
    killswitch: Any
    rollouts: Rollouts
    estimator: Estimator
    budgets: AdmissionBudgets
    triggers: Triggers
    store: Any
    changes: Changes


async def create(req: CreateRequest, deps: Deps) -> Admission:
    principal = deps.identity.verify(req.principal)             # signed by the edge
    product = deps.configs.product(req.agent)
    if await deps.killswitch.product_halted(product.name):
        return Admission.refused("product-halted", status=503)
    release = deps.rollouts.release_for(product.name, principal)   # canary or current
    cfg = deps.configs.load(product.name, release)
    estimate = deps.estimator.run_cost(cfg, req.input)             # §72.6.1
    verdict = await deps.budgets.admit(product.tenant, product.name, estimate)
    if not verdict.ok:                                             # §98.4: at admission
        return Admission.refused(verdict.problem_type, status=429,
                                 retry_after=verdict.resets_at)
    run = RunSpec.new(product=product.name, tenant=product.tenant, release=release,
                      principal=principal.id, input=req.input,
                      trigger=deps.triggers.classify(req.trigger),  # untrusted? (§99.4)
                      budget=admit_run(cfg, verdict.stack))         # §98.4 hold included
    token = deps.identity.sign_run_token(run)                      # §101.1.1
    await deps.store.create_and_enqueue(run, token,                # one transaction
                                        cls=cfg.claim_class, webhook=req.webhook)
    deps.changes.note_run_started(run.id, release)                 # per-config metrics
    return Admission.accepted(run.public())
