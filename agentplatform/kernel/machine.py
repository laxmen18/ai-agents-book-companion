"""machine.py: the platform kernel's pure transition (sections 98.2, 98.7).

`transition(rs, event, cfg)` returns the next state and the events to append,
and does nothing else: no model call, no database, no tool. It is section
39.7's `step_and_emit` with thirteen states and the product's configuration
as a third argument, and it is what the property test of section 98.8 plays
random event sequences through. Terminal states absorb every event; an event
that cannot happen in the current state (a late approval, a stale result)
changes nothing.
"""
from __future__ import annotations

import copy
import dataclasses
from enum import Enum

from agentplatform.kernel.runs import (S, SUSPENDED, TERMINAL, Event, RunState, ToolCall,
                                       call_hash)


class Violation(str, Enum):
    COUNTERS = "impossible counters"
    SPEND = "negative spend"
    TERMINAL_PENDING = "terminal state with pending calls or a resume key"
    APPROVAL_WITHOUT_ID = "awaiting approval with no approval id"
    TOOLS_WITHOUT_CALLS = "executing tools with no pending calls"
    DEPTH = "sub-task deeper than one"
    CHILDREN = "awaiting sub-tasks with no children"
    INTENT_LEFT_BEHIND = "an intent from an earlier step, unsettled, outside cancelling"


def check_invariants(rs: RunState) -> list[Violation]:
    """Section 43.6's rules, for the platform's states."""
    v = []
    if rs.step < 0 or rs.seq < 0 or rs.tool_calls_made < 0:
        v.append(Violation.COUNTERS)
    if rs.spent_usd < 0:
        v.append(Violation.SPEND)
    if rs.machine in TERMINAL and (rs.pending_calls or rs.resume_key):
        v.append(Violation.TERMINAL_PENDING)
    if rs.machine is S.AWAITING_APPROVAL and not rs.approval_id:
        v.append(Violation.APPROVAL_WITHOUT_ID)
    if rs.machine is S.EXECUTING_TOOLS and not rs.pending_calls:
        v.append(Violation.TOOLS_WITHOUT_CALLS)
    if rs.depth > 1:
        v.append(Violation.DEPTH)
    if rs.machine is S.AWAITING_SUBTASKS and not rs.children:
        v.append(Violation.CHILDREN)
    if rs.machine not in (S.CANCELLING, *TERMINAL) and any(
            e.status == "intent" and e.step < rs.step - 1 for e in rs.effects):
        v.append(Violation.INTENT_LEFT_BEHIND)
    return v


def _calls(rows) -> list[ToolCall]:
    return [ToolCall(i, n, a) for i, n, a in rows]


def _move(rs: RunState, to: S, **changes) -> RunState:
    new = dataclasses.replace(rs, machine=to, seq=rs.seq + 1, **changes)
    if to in SUSPENDED:
        new = dataclasses.replace(new, suspended_at=changes.get("suspended_at", new.suspended_at),
                                  suspended_seq=new.seq)
    if to in TERMINAL:
        new = dataclasses.replace(new, pending_calls=[], resume_key=None, approval_id=None)
    return new


def transition(rs: RunState, ev: Event, cfg) -> tuple[RunState, list[Event]]:
    if rs.machine in TERMINAL:
        return rs, []                                       # absorbing: a finished run never changes
    rs = copy.deepcopy(rs)
    m, k, d = rs.machine, ev.kind, ev.data
    out: RunState | None = None

    if k == "cancel" and m is not S.CANCELLING:
        out = _move(rs, S.CANCELLING, note=d.get("reason"), resume_key=None, approval_id=None)

    elif m in (S.START, S.AWAITING_MODEL):
        if k == "completion":
            spent = rs.spent_usd + float(d.get("cost_usd", 0.0))
            calls = _calls(d["calls"])
            if calls:
                out = _move(rs, S.EXECUTING_TOOLS, pending_calls=calls, step=rs.step + 1,
                            spent_usd=spent, served_by=d.get("served_by", ""))
            else:
                out = _move(rs, S.ANSWERED, answer=d.get("content") or "", step=rs.step + 1,
                            spent_usd=spent, served_by=d.get("served_by", ""))
            if out.step > cfg.budgets.run_steps and out.machine is S.EXECUTING_TOOLS:
                out = _move(rs, S.BUDGET_EXHAUSTED, note="step budget", spent_usd=spent,
                            step=rs.step + 1)
        elif k == "model_paused":
            out = _move(rs, S.MODEL_PAUSED, note=d.get("reason"), resume_key="route_healthy",
                        suspended_at=ev.at)
        elif k == "budget_exhausted":
            to = S.NEEDS_BUDGET if cfg.on_exhausted == "suspend" else S.BUDGET_EXHAUSTED
            out = _move(rs, to, note=d.get("detail"),
                        resume_key="topup" if to is S.NEEDS_BUDGET else None,
                        suspended_at=ev.at)
        elif k == "rate_limited":
            out = _move(rs, S.BACKING_OFF, resume_key="timer", suspended_at=ev.at)
        elif k == "model_failed":
            out = _move(rs, S.FAILED, note=d.get("error"))
        elif k == "start" and m is S.START:
            out = _move(rs, S.AWAITING_MODEL, started_at=ev.at)

    elif m is S.EXECUTING_TOOLS:
        done = {r["call_id"] for r in d.get("results", [])}
        made = rs.tool_calls_made + len(done)
        counts = dict(rs.tool_counts)
        for r in d.get("results", []):
            if r.get("ok", True) and r.get("tool"):
                counts[r["tool"]] = counts.get(r["tool"], 0) + 1
        if k == "tool_results":
            out = _move(rs, S.AWAITING_MODEL, pending_calls=[], tool_calls_made=made,
                        approved_calls=[], tool_counts=counts)
        elif k == "approval_requested":
            left = [c for c in rs.pending_calls if c.id not in done]
            out = _move(rs, S.AWAITING_APPROVAL, pending_calls=left, tool_calls_made=made,
                        tool_counts=counts,
                        approval_id=d["approval_id"], resume_key=f"approval:{d['approval_id']}",
                        suspended_at=ev.at)
        elif k == "subtasks_started":
            out = _move(rs, S.AWAITING_SUBTASKS, pending_calls=[], children=list(d["children"]),
                        resume_key=f"children:{rs.run_id}", suspended_at=ev.at)

    elif m is S.AWAITING_APPROVAL:
        if k == "approved" and d.get("approval_id") == rs.approval_id:
            covered = [call_hash(c) for c in rs.pending_calls
                       if call_hash(c) in set(d.get("covers", []))]
            out = _move(rs, S.EXECUTING_TOOLS, approval_id=None, resume_key=None,
                        approved_calls=covered, suspended_at=None)
        elif k in ("denied", "expired") and d.get("approval_id") == rs.approval_id:
            out = _move(rs, S.AWAITING_MODEL, approval_id=None, resume_key=None,
                        pending_calls=[], suspended_at=None, note=f"approval {k}")

    elif m is S.NEEDS_BUDGET:
        if k == "topup":
            out = _move(rs, S.AWAITING_MODEL, resume_key=None, suspended_at=None)
        elif k == "budget_expired":
            out = _move(rs, S.BUDGET_EXHAUSTED, note="no top-up within 24 h")

    elif m is S.AWAITING_SUBTASKS:
        if k == "children_done":
            out = _move(rs, S.AWAITING_MODEL, resume_key=None, children=[], suspended_at=None)

    elif m is S.MODEL_PAUSED:
        if k == "route_healthy":
            out = _move(rs, S.AWAITING_MODEL, resume_key=None, suspended_at=None)
        elif k == "pause_expired":
            out = _move(rs, S.FAILED, note="paused past the product's limit")

    elif m is S.BACKING_OFF:
        if k == "timer":
            out = _move(rs, S.AWAITING_MODEL, resume_key=None, suspended_at=None)

    elif m is S.CANCELLING:
        if k == "still_cancelling":
            out = dataclasses.replace(rs, seq=rs.seq + 1)
        elif k == "cancelled":
            out = _move(rs, S.CANCELLED)

    if out is None:
        return rs, []                                       # impossible here: nothing changes
    emitted = [dataclasses.replace(ev, seq=out.seq)]
    return out, emitted


def possible_in(rs: RunState) -> list[Event]:
    """Events that can happen in this state, for the property test."""
    m = rs.machine
    c = [["c1", "runbooks.search", {"q": "x"}]]
    common = [Event("cancel", {"reason": "test"})]
    table = {
        S.START: [Event("start"), Event("completion", {"content": "done", "calls": [],
                                                       "cost_usd": 0.01})],
        S.AWAITING_MODEL: [Event("completion", {"content": None, "calls": c, "cost_usd": 0.02}),
                           Event("completion", {"content": "done", "calls": [], "cost_usd": 0.02}),
                           Event("model_paused", {"reason": "primary down"}),
                           Event("budget_exhausted", {"detail": "run"}),
                           Event("rate_limited", {"delay_s": 5}), Event("model_failed", {"error": "x"})],
        S.EXECUTING_TOOLS: [Event("tool_results", {"results": [{"call_id": "c1"}]}),
                            Event("approval_requested", {"approval_id": "ap-1", "results": []}),
                            Event("subtasks_started", {"children": ["k1"]})],
        S.AWAITING_APPROVAL: [Event("approved", {"approval_id": rs.approval_id,
                                                 "covers": [call_hash(x) for x in rs.pending_calls]}),
                              Event("denied", {"approval_id": rs.approval_id}),
                              Event("expired", {"approval_id": rs.approval_id})],
        S.NEEDS_BUDGET: [Event("topup"), Event("budget_expired")],
        S.AWAITING_SUBTASKS: [Event("children_done")],
        S.MODEL_PAUSED: [Event("route_healthy"), Event("pause_expired")],
        S.BACKING_OFF: [Event("timer")],
        S.CANCELLING: [Event("still_cancelling", {"waiting_on": ["k"]}),
                       Event("cancelled", {"compensations": []})],
    }
    return table.get(m, []) + ([] if m in TERMINAL else common)


IMPOSSIBLE = [
    Event("approved", {"approval_id": "ap-stale", "covers": []}),    # a late approval
    Event("approved", {"approval_id": "ap-1", "covers": []}),        # for a run cancelled meanwhile
    Event("tool_results", {"results": [{"call_id": "c-old"}]}),      # a result after a re-issue
    Event("children_done"), Event("timer"), Event("topup"),
]
