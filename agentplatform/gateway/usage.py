"""usage.py: one record per model call, and the ledger they go in (97.6).

The gateway is the one place a call's cost is known: tokens from the
response, price from the versioned catalogue, payer from the CallContext.
Cost is computed when the record is written and never recomputed, so last
month's report does not move when this month's prices do. A record that
cannot be written is queued locally and retried: a lost record is a
reconciliation discrepancy, not a reason to fail a run.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, fields
from datetime import date, datetime
from decimal import Decimal

from agentplatform.types import utcnow


@dataclass(frozen=True)
class UsageRecord:
    at: datetime
    tenant: str
    product: str
    run_id: str
    step: int
    principal: str
    route_hint: str | None
    model_id: str                 # platform name
    served_by: str                # pinned provider model
    fallback_depth: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int         # §8.4.3: billed even when not shown
    price_version: str            # which price table priced this record
    cost_usd: Decimal             # computed at write time, never recomputed
    latency_ms: int
    ttft_ms: int | None           # time to first token, for streamed calls
    outcome: str                  # ok, or the error class of §97.2.2
    attempt: int

    @classmethod
    def from_response(cls, resp, ctx, entry, price, cost, depth) -> "UsageRecord":
        u = resp.usage
        return cls(at=resp.completed_at, tenant=ctx.tenant, product=ctx.product,
                   run_id=ctx.run_id, step=ctx.step, principal=ctx.principal,
                   route_hint=ctx.route_hint, model_id=entry.id,
                   served_by=entry.provider_model, fallback_depth=depth,
                   input_tokens=u.input_tokens, cached_input_tokens=u.cached_input_tokens,
                   output_tokens=u.output_tokens, reasoning_tokens=u.reasoning_tokens,
                   price_version=price.version, cost_usd=cost, latency_ms=resp.latency_ms,
                   ttft_ms=resp.ttft_ms, outcome="ok", attempt=resp.attempt)

    @property
    def provider(self) -> str:
        return self.model_id.partition("/")[0]


_COLS = [f.name for f in fields(UsageRecord)]


@dataclass(frozen=True)
class Discrepancy:
    provider: str
    day: date
    ours_usd: Decimal
    invoiced_usd: Decimal

    @property
    def relative(self) -> float:
        return float(abs(self.invoiced_usd - self.ours_usd) / self.invoiced_usd) \
            if self.invoiced_usd else float("inf")


class UsageLedger:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.lock = threading.Lock()
        self.pending: list[UsageRecord] = []        # written when the store is back
        self.available = True                       # chaos tests turn it off
        self.db.execute(f"CREATE TABLE IF NOT EXISTS usage ({', '.join(_COLS)})")
        self.tickets: list[Discrepancy] = []
        self.observers: list = []                   # e.g. the PrefixMonitor, fed per record

    def write(self, rec: UsageRecord) -> None:
        for observe in self.observers:
            try:
                observe(rec)
            except Exception:                       # an observer never loses a record
                pass
        try:
            self._insert(rec)
        except Exception:
            self.pending.append(rec)
        else:
            self.flush()

    def _insert(self, rec: UsageRecord) -> None:
        if not self.available:
            raise sqlite3.OperationalError("usage store unavailable")
        row = [getattr(rec, c) for c in _COLS]
        row = [str(v) if isinstance(v, Decimal) else v.isoformat()
               if isinstance(v, datetime) else v for v in row]
        with self.lock:
            self.db.execute(f"INSERT INTO usage VALUES ({','.join('?' * len(_COLS))})", row)

    def flush(self) -> int:
        done = 0
        while self.pending and self.available:
            self._insert(self.pending[0])
            self.pending.pop(0)
            done += 1
        return done

    def records(self, **where) -> list[UsageRecord]:
        sql = "SELECT * FROM usage"
        if where:
            sql += " WHERE " + " AND ".join(f"{k}=?" for k in where)
        with self.lock:
            rows = self.db.execute(sql, tuple(where.values())).fetchall()
        out = []
        for r in rows:
            d = dict(zip(_COLS, r))
            d["at"] = datetime.fromisoformat(d["at"])
            d["cost_usd"] = Decimal(d["cost_usd"])
            out.append(UsageRecord(**d))
        return out

    def spend(self, *, group_by: str = "product") -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for r in self.records():
            k = getattr(r, group_by)
            out[k] = out.get(k, Decimal(0)) + r.cost_usd
        return out

    def reconcile(self, provider: str, day: date, invoiced_usd: Decimal,
                  tolerance: float = 0.01) -> Discrepancy | None:
        """The daily job: our records for a provider and day against its usage
        report. Above `tolerance`, a ticket for the platform team."""
        ours = sum((r.cost_usd for r in self.records()
                    if r.provider == provider and r.at.date() == day), Decimal(0))
        d = Discrepancy(provider, day, ours, Decimal(invoiced_usd))
        if d.relative > tolerance:
            self.tickets.append(d)
            return d
        return None


class TicketBook:
    """The budget side of settlement, standalone: a reservation per ticket,
    replaced by the actual cost (section 72.6). Chapter 98's RunBudget does
    the same over the five-scope stack and is what the kernel passes in."""

    def __init__(self):
        self.reserved: dict[str, Decimal] = {}
        self.settled: dict[str, Decimal] = {}

    def reserve(self, ticket: str, usd: Decimal) -> str:
        self.reserved[ticket] = Decimal(usd)
        return ticket

    async def settle(self, ticket: str, actual: Decimal) -> None:
        if ticket in self.settled:
            raise ValueError(f"ticket {ticket} settled twice")
        self.reserved.pop(ticket, None)
        self.settled[ticket] = Decimal(actual)


def today() -> date:
    return utcnow().date()
