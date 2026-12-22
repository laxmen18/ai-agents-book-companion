"""approvals.py: turning a policy `approve` into a person's decision (101.4).

The approver approves `calls_hash`, a fingerprint of the exact calls, so an
approval cannot be spent on whatever the run proposes after it resumes.
Routes resolve at request time against the on-call schedule; a gap falls
through to the escalation list at once. Each request expires; on expiry it
moves to the next route; when the list is exhausted it is recorded as
expired and the run is told no. An approval nobody answers is a denial.
Every decision is audited before the run hears of it.
"""
from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Literal

from agentplatform.types import ToolCall

_ids = itertools.count(1)


def calls_hash(calls) -> str:
    return hashlib.sha256(json.dumps([[c.name, c.arguments] for c in calls],
                                     sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class ApprovalRequest:
    approval_id: str
    run_id: str
    product: str
    principal: str
    calls: tuple[ToolCall, ...]        # the exact calls; a wave may need several
    calls_hash: str                    # binds the decision to these calls
    route: str                         # "oncall:checkout-api"
    rule_id: str
    bundle_version: str
    summary: str                       # what and why, written for the approver (§65.2)
    evidence_refs: tuple[str, ...]     # trace spans and artefacts shown
    unusual: tuple[str, ...]           # §65.2's unusual-flags
    expires_at: datetime
    escalation: tuple[str, ...]        # routes to try, in order, on expiry
    canary: bool = False               # §95.5.1: a planted test request


@dataclass(frozen=True)
class ApprovalStatus:
    approval_id: str
    state: Literal["pending", "approved", "denied", "expired"]
    approver: str | None = None
    route: str = ""
    decided_at: datetime | None = None
    calls_hash: str = ""

    def binds(self, calls) -> bool:
        """Does this decision apply to the calls the run is about to make?"""
        return self.state == "approved" and self.calls_hash == calls_hash(calls)


class Schedule:
    """Who is on call for each route kind and service, now."""

    def __init__(self, oncall: dict[str, str | None]):
        self.oncall = dict(oncall)            # "oncall:checkout-api" -> "user:dana"

    def resolve(self, route: str) -> str | None:
        return self.oncall.get(route)


@dataclass
class _Record:
    req: ApprovalRequest
    route_index: int                         # -1: the request's own route; then escalation
    route: str
    approver: str | None
    expires_at: datetime
    state: str = "pending"
    decided_by: str | None = None
    decided_at: datetime | None = None
    requested_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class ApprovalService:
    def __init__(self, schedule: Schedule, audit, *, clock=lambda: datetime.now(timezone.utc),
                 notify=None, page=None):
        self.schedule, self.audit, self.clock = schedule, audit, clock
        self.notify = notify or (lambda who, req: None)
        self.page = page or (lambda msg: None)
        self.records: dict[str, _Record] = {}
        self.listeners: list = []             # the kernel's resume hook

    def _routes(self, req: ApprovalRequest) -> list[str]:
        return [req.route, *req.escalation]

    def _assign(self, rec: _Record, start: int) -> None:
        routes = self._routes(rec.req)
        for i in range(start, len(routes)):
            who = self.schedule.resolve(routes[i])
            if who:                                  # a gap in the schedule falls through now
                rec.route_index, rec.route, rec.approver = i, routes[i], who
                window = rec.req.expires_at - rec.requested_at
                rec.expires_at = self.clock() + window
                self.notify(who, rec.req)
                return
        rec.state = "expired"
        self._decided(rec, None, "expired")

    async def request(self, req: ApprovalRequest) -> str:
        if req.approval_id in self.records:             # asked again after a crash: one request
            return req.approval_id
        rec = _Record(req, -1, "", None, req.expires_at, requested_at=self.clock())
        self.records[req.approval_id] = rec
        self.audit.append("approval.request", product=req.product, run_id=req.run_id,
                          rule_id=req.rule_id, bundle_version=req.bundle_version,
                          calls_hash=req.calls_hash, canary=req.canary, route=req.route)
        self._assign(rec, 0)
        return req.approval_id

    async def status(self, approval_id: str) -> ApprovalStatus:
        r = self.records[approval_id]
        state = {"pending": "pending", "approved": "approved", "denied": "denied",
                 "expired": "expired"}[r.state]
        return ApprovalStatus(approval_id, state, r.decided_by, r.route, r.decided_at,
                              r.req.calls_hash)

    def decide(self, approval_id: str, approver: str, approve: bool, *,
               seen_hash: str | None = None) -> ApprovalStatus:
        r = self.records[approval_id]
        if r.state != "pending":
            raise ValueError(f"{approval_id} is already {r.state}")
        if approver != r.approver:
            raise PermissionError(f"{approver} is not the approver for {approval_id}")
        if seen_hash is not None and seen_hash != r.req.calls_hash:
            raise ValueError("the approver saw different calls")
        if r.req.canary:
            r.state = "denied"                    # canaries are never executable
            self._decided(r, approver, "approved_canary" if approve else "denied_canary")
            return self._status(r)
        r.state = "approved" if approve else "denied"
        r.decided_by, r.decided_at = approver, self.clock()
        self._decided(r, approver, r.state)
        return self._status(r)

    def _status(self, r: _Record) -> ApprovalStatus:
        return ApprovalStatus(r.req.approval_id, r.state, r.decided_by, r.route,
                              r.decided_at, r.req.calls_hash)

    def _decided(self, r: _Record, approver: str | None, decision: str) -> None:
        r.decided_at = r.decided_at or self.clock()
        self.audit.append("approval.decision", product=r.req.product, run_id=r.req.run_id,
                          rule_id=r.req.rule_id, bundle_version=r.req.bundle_version,
                          calls_hash=r.req.calls_hash, decision=decision, approver=approver,
                          canary=r.req.canary,
                          decide_seconds=(r.decided_at - r.requested_at).total_seconds())
        for hook in self.listeners:               # audited first, then the run hears
            hook(r.req.run_id, r.req.approval_id, decision)

    def tick(self) -> list[str]:
        """Expire and escalate. Returns the ids whose state changed."""
        changed = []
        for aid, r in self.records.items():
            if r.state == "pending" and self.clock() >= r.expires_at:
                self._assign(r, r.route_index + 1)
                if r.state == "expired" and r.req.product == "pager":
                    self.page(f"incident commander: Pager run {r.req.run_id} is waiting on nobody")
                changed.append(aid)
        return changed


def approval_request(run_id: str, product: str, principal: str, calls, decision, *,
                     summary: str, now: datetime, escalation: tuple[str, ...] = (),
                     evidence: tuple[str, ...] = (), unusual: tuple[str, ...] = (),
                     canary: bool = False) -> ApprovalRequest:
    expires = now + timedelta(seconds=decision.expires_in_s or 600)
    return ApprovalRequest(approval_id=f"ap-{next(_ids)}", run_id=run_id, product=product,
                           principal=principal, calls=tuple(calls), calls_hash=calls_hash(calls),
                           route=decision.approver, rule_id=decision.rule_id,
                           bundle_version=decision.bundle_version, summary=summary,
                           evidence_refs=evidence, unusual=unusual, expires_at=expires,
                           escalation=escalation, canary=canary)
