"""permissions.py: the permission engine (section 99.4).

"May this run call this tool at all?" answered once per run and again on
every resume, as the intersection of three sets: what the principal may do
now, what the product may do on anyone's behalf, and what the run asked for.
Intersection, never union: neither the product nor the user can lend the
other authority it lacks (section 23.2.3). The policy engine of Chapter 101
answers the other question, call by call.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

MAX_CHILD_LIFETIME = 3600.0


def now() -> float:
    return time.time()


@dataclass(frozen=True)
class Principal:
    id: str                              # "user:alice", "svc:maintainer-scheduler"
    kind: str = "user"


@dataclass(frozen=True)
class ProductScope:
    product: str
    scope: frozenset[str]
    untrusted_scope: frozenset[str]      # section 62.7: untrusted input narrows authority
    capability_ttl_s: float = 900.0


@dataclass(frozen=True)
class Trigger:
    source: str = "api"
    untrusted: bool = False              # an inbound email, a public form


@dataclass
class BudgetShare:
    """Section 58.1.1: a share taken from a parent, never copied."""
    usd: float

    def take(self, share: float) -> "BudgetShare":
        part = self.usd * share
        self.usd -= part
        return BudgetShare(part)


@dataclass(frozen=True)
class Capability:
    principal: str
    permissions: frozenset[str]
    budget: BudgetShare | None           # section 58.1.1
    depth: int
    expires_at: float

    def derive(self, *, share: float, permissions: frozenset[str]) -> "Capability":
        assert permissions <= self.permissions        # never widen
        return Capability(
            principal=self.principal,
            permissions=permissions,                  # usually narrower
            budget=self.budget.take(share) if self.budget else None,
            depth=self.depth + 1,
            expires_at=min(self.expires_at, now() + MAX_CHILD_LIFETIME))

    def expired(self, at: float | None = None) -> bool:
        return (at if at is not None else now()) >= self.expires_at

    def permits(self, permission: str) -> bool:
        """An empty permission is "nothing beyond the run itself"."""
        return not self.expired() and (not permission or permission in self.permissions)

    def holds(self, needed: frozenset[str]) -> bool:
        return not self.expired() and needed <= self.permissions


class IdentityProvider:
    """The company directory: people, groups, and what each group may do.
    Looked up at mint time, never cached across a resume (section 99.4)."""

    def __init__(self, groups: dict[str, frozenset[str]] | None = None):
        self.group_perms: dict[str, frozenset[str]] = dict(groups or {})
        self.members: dict[str, set[str]] = {}
        self.history: list[tuple[float, str, str, str]] = []    # (at, op, principal, group)
        self.lookups = 0

    def add(self, principal: str, group: str) -> None:
        self.members.setdefault(principal, set()).add(group)
        self.history.append((now(), "add", principal, group))

    def remove(self, principal: str, group: str) -> None:
        self.members.get(principal, set()).discard(group)
        self.history.append((now(), "remove", principal, group))

    def permissions(self, principal: Principal, at: float | None = None) -> frozenset[str]:
        self.lookups += 1
        out: set[str] = set()
        for g in self.members.get(principal.id, ()):
            out |= self.group_perms.get(g, frozenset())
        return frozenset(out)


@dataclass(frozen=True)
class CapabilityRequest:
    """What `mint_capability` needs of a run: the kernel's RunSpec has these."""
    requested_permissions: frozenset[str]
    trigger: Trigger = field(default_factory=Trigger)
    budget: BudgetShare | None = None
    depth: int = 0


def mint_capability(principal: Principal, product: ProductScope,
                    run: RunSpec, idp: IdentityProvider) -> Capability:
    user_perms = idp.permissions(principal, at=now())      # current, not cached
    scope = product.untrusted_scope if run.trigger.untrusted else product.scope
    perms = user_perms & scope & run.requested_permissions
    return Capability(principal=principal.id, permissions=frozenset(perms),
                      budget=run.budget, depth=run.depth,
                      expires_at=now() + product.capability_ttl_s)


RunSpec = CapabilityRequest          # the annotation's name in print; see kernel/runs.py
