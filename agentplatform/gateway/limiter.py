"""limiter.py: sharing a provider account's limit (section 97.4).

Three pieces. A `LeaseCoordinator` holds each provider model's capacity in
one row and leases it to gateway replicas in blocks of about two seconds of
traffic. A replica's `Limiter` spends its block locally, dividing it among
tenants by floors and weights (`FairShare`). And a retry budget per
provider model caps retries at a tenth of first attempts over a rolling
minute, whatever each call's own policy says.

Postgres's row lock is SQLite's `BEGIN IMMEDIATE` here.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from agentplatform.gateway.catalogue import ModelEntry
from agentplatform.gateway.errors import CapacityTimeout
from agentplatform.types import Usage

Clock = Callable[[], float]


class CoordinatorUnavailable(Exception):
    pass


class LeaseCoordinator:
    """One row per provider model: tokens per minute. A lease is a block of
    that capacity, valid for `ttl_s`. The total of unexpired leases may not
    exceed the capacity of one lease period times `overcommit`: leasing a
    little above the nominal limit offsets the slack of unused leases, and
    the provider's own enforcement is the backstop (section 97.4.2)."""

    def __init__(self, path: str = ":memory:", *, ttl_s: float = 2.0,
                 overcommit: float = 1.05, clock: Clock = time.monotonic):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.lock = threading.Lock()
        self.ttl_s, self.overcommit, self.clock = ttl_s, overcommit, clock
        self.available = True                       # chaos tests turn it off
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS capacity (model TEXT PRIMARY KEY,
                                                 tokens_per_min INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS leases (id INTEGER PRIMARY KEY, model TEXT NOT NULL,
                                               replica TEXT NOT NULL, tokens INTEGER NOT NULL,
                                               expires REAL NOT NULL);
        """)

    def set_capacity(self, model: str, tokens_per_min: int) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO capacity VALUES (?, ?)",
                            (model, tokens_per_min))

    def capacity(self, model: str) -> int:
        row = self.db.execute("SELECT tokens_per_min FROM capacity WHERE model=?",
                              (model,)).fetchone()
        if row is None:
            raise KeyError(model)
        return row[0]

    def lease(self, model: str, replica: str, want: int) -> tuple[int, float]:
        """Grant up to `want` tokens, valid until the returned expiry."""
        if not self.available:
            raise CoordinatorUnavailable(model)
        now = self.clock()
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")              # the row lock
            try:
                self.db.execute("DELETE FROM leases WHERE expires <= ?", (now,))
                cap = self.capacity(model) * self.ttl_s / 60 * self.overcommit
                out = self.db.execute("SELECT COALESCE(SUM(tokens), 0) FROM leases "
                                      "WHERE model=?", (model,)).fetchone()[0]
                grant = max(0, min(want, int(cap - out)))
                expires = now + self.ttl_s
                if grant:
                    self.db.execute("INSERT INTO leases (model, replica, tokens, expires) "
                                    "VALUES (?, ?, ?, ?)", (model, replica, grant, expires))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return grant, expires

    def outstanding(self, model: str) -> int:
        now = self.clock()
        return self.db.execute("SELECT COALESCE(SUM(tokens), 0) FROM leases "
                               "WHERE model=? AND expires > ?", (model, now)).fetchone()[0]


@dataclass(frozen=True)
class TenantShare:
    weight: float
    floor: float                     # fraction of the account's capacity, always served


class FairShare:
    """Who goes next when capacity is short. A tenant served below its floor
    over the fairness window goes first; above the floors, the tenant with
    the least service per unit of weight goes next. Only tenants with
    waiting requests take part, so unused capacity flows to whoever needs it."""

    def __init__(self, shares: dict[str, TenantShare], default=TenantShare(1.0, 0.0)):
        self.shares, self.default = shares, default

    def share(self, tenant: str) -> TenantShare:
        return self.shares.get(tenant, self.default)

    def order(self, waiting: list[str], served: dict[str, float], capacity: float) -> list[str]:
        def key(t: str):
            s = self.share(t)
            got = served.get(t, 0.0)
            below_floor = got < s.floor * capacity
            return (0 if below_floor else 1, got / s.weight, t)
        return sorted(set(waiting), key=key)


@dataclass
class Waiter:
    tenant: str
    tokens: int
    granted: bool = False
    event: asyncio.Event | None = None


@dataclass
class _Pool:
    tokens: float = 0.0
    expires: float = 0.0
    recent: deque = field(default_factory=deque)     # (t, tokens) drawn, for lease sizing


class Limiter:
    """One gateway replica's view of every provider model's limit."""

    def __init__(self, replica: str, coordinator: LeaseCoordinator, fair: FairShare, *,
                 clock: Clock = time.monotonic, share_window_s: float = 10.0,
                 retry_ratio: float = 0.10, retry_window_s: float = 60.0,
                 static_share: float = 0.5, expected_replicas: int = 3,
                 min_lease: int = 2_000):
        self.replica, self.coordinator, self.fair, self.clock = replica, coordinator, fair, clock
        self.share_window_s, self.retry_ratio, self.retry_window_s = (share_window_s,
                                                                      retry_ratio, retry_window_s)
        self.static_share, self.expected_replicas = static_share, expected_replicas
        self.min_lease = min_lease
        self.pools: dict[str, _Pool] = {}
        self.queues: dict[str, deque[Waiter]] = {}
        self.served: dict[str, deque] = {}           # model -> (t, tenant, tokens)
        self.attempts: dict[str, deque] = {}         # model -> (t, "first" | "retry")
        self.outstanding: dict[tuple[str, str], deque[int]] = {}
        self.degraded = False                         # running on the static share
        self.refused_retries = 0

    # -- capacity -------------------------------------------------------------
    def _pool(self, model: str) -> _Pool:
        return self.pools.setdefault(model, _Pool())

    def _refill(self, model: str, need: int) -> None:
        pool, now = self._pool(model), self.clock()
        if pool.expires <= now:
            pool.tokens = 0.0                        # an expired lease's remainder goes back
        if pool.tokens >= need:
            return
        while pool.recent and pool.recent[0][0] < now - self.coordinator.ttl_s:
            pool.recent.popleft()
        want = max(need, self.min_lease, 2 * sum(n for _, n in pool.recent))   # ~2 s of traffic
        try:
            grant, expires = self.coordinator.lease(model, self.replica, want)
            self.degraded = False
        except CoordinatorUnavailable:
            # Continue on what is left, then on a conservative static share.
            self.degraded = True
            if pool.expires > now:
                return
            per_period = (self.coordinator.capacity(model) * self.coordinator.ttl_s / 60
                          / self.expected_replicas * self.static_share)
            grant, expires = int(per_period), now + self.coordinator.ttl_s
        if grant:
            pool.tokens = (pool.tokens if pool.expires > now else 0.0) + grant
            pool.expires = expires

    def _served(self, model: str) -> dict[str, float]:
        now, q = self.clock(), self.served.setdefault(model, deque())
        while q and q[0][0] < now - self.share_window_s:
            q.popleft()
        out: dict[str, float] = {}
        for _, tenant, n in q:
            out[tenant] = out.get(tenant, 0.0) + n
        return out

    def enqueue(self, model: str, tenant: str, tokens: int) -> Waiter:
        w = Waiter(tenant, tokens)
        self.queues.setdefault(model, deque()).append(w)
        return w

    def dispatch(self, model: str) -> list[Waiter]:
        """Grant waiting requests in fair order while the pool allows."""
        queue = self.queues.get(model)
        granted: list[Waiter] = []
        while queue:
            capacity = (self.coordinator.capacity(model) * self.share_window_s / 60)
            tenant = self.fair.order([w.tenant for w in queue], self._served(model), capacity)[0]
            w = next(x for x in queue if x.tenant == tenant)    # FIFO within a tenant
            self._refill(model, w.tokens)
            pool = self._pool(model)
            if pool.tokens < w.tokens:
                break
            pool.tokens -= w.tokens
            now = self.clock()
            pool.recent.append((now, w.tokens))
            self.served.setdefault(model, deque()).append((now, w.tenant, w.tokens))
            queue.remove(w)
            w.granted = True
            if w.event:
                w.event.set()
            granted.append(w)
        return granted

    async def acquire(self, entry: ModelEntry, tenant: str, tokens: int, *,
                      timeout: float, poll_s: float = 0.01) -> None:
        model = entry.provider_model
        w = self.enqueue(model, tenant, tokens)
        w.event = asyncio.Event()
        deadline = self.clock() + max(0.0, timeout)
        while True:
            self.dispatch(model)
            if w.granted:
                break
            left = deadline - self.clock()
            if left <= 0:
                self.queues[model].remove(w)
                raise CapacityTimeout(f"{tenant} on {entry.id}: no capacity within the deadline")
            try:
                await asyncio.wait_for(w.event.wait(), timeout=min(poll_s, left))
            except asyncio.TimeoutError:
                pass
        self.attempts.setdefault(model, deque()).append((self.clock(), "attempt"))
        self.outstanding.setdefault((model, tenant), deque()).append(tokens)

    def refund(self, entry: ModelEntry, tenant: str, tokens: int) -> None:
        """A call that failed without consuming tokens gives its capacity back."""
        model = entry.provider_model
        out = self.outstanding.get((model, tenant))
        if out:
            out.popleft()
        self._pool(model).tokens += tokens
        self.served.setdefault(model, deque()).append((self.clock(), tenant, -tokens))

    def reconcile(self, entry: ModelEntry, tenant: str, usage: Usage) -> None:
        """Charge the difference between what the call used and what was estimated."""
        model = entry.provider_model
        out = self.outstanding.get((model, tenant))
        est = out.popleft() if out else 0
        actual = usage.input_tokens + usage.output_tokens + usage.reasoning_tokens
        diff = actual - est
        self._pool(model).tokens -= diff
        self.served.setdefault(model, deque()).append((self.clock(), tenant, diff))

    # -- the retry budget ------------------------------------------------------
    def retry_budget_ok(self, entry: ModelEntry) -> bool:
        """May one more retry go to this provider model? Retries are capped at
        `retry_ratio` of first attempts over the rolling window (section 97.4.1).
        A yes is counted as a retry."""
        now, q = self.clock(), self.attempts.setdefault(entry.provider_model, deque())
        while q and q[0][0] < now - self.retry_window_s:
            q.popleft()
        retries = sum(1 for _, k in q if k == "retry")
        firsts = sum(1 for _, k in q if k == "attempt") - retries
        if retries + 1 > self.retry_ratio * firsts:
            self.refused_retries += 1
            return False
        q.append((now, "retry"))
        return True
