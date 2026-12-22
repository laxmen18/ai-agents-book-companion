"""progress.py: what users see of a run while it works (section 103.2).

Progress is read from the run's event log, the source of truth: a stream
resumes from `Last-Event-ID` with exactly what it missed, and a webhook
carries the sequence number so a receiver can drop duplicates and restore
order. Everything that leaves goes through `public_event`: plain labels,
plan updates, partial results and input requests leave; prompts, tool
arguments, policy decisions and retrieved content do not.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass, field

TERMINAL = {"answered", "failed", "cancelled", "budget_exhausted"}

LABELS = {      # section 75.2's per-product label templates, versioned with the release
    "pager": {"telemetry.query_metrics": "Checking {metric} for {service}",
              "telemetry.search_logs": "Searching logs for {service}",
              "deploys.list_recent": "Looking at recent deploys of {service}",
              "deploys.rollback": "Proposing a rollback of {service}",
              "chat.post_incident_summary": "Posting a summary to {channel}"},
    "maintainer": {"tests.run": "Running tests in {target}", "code.search": "Searching the code"},
}
GENERIC = "Working"
_FIELD = re.compile(r"\{(\w+)\}")


def label(product: str, tool: str, args: dict, lint: list | None = None) -> str:
    tpl = LABELS.get(product, {}).get(tool)
    if tpl is None:
        if lint is not None:
            lint.append(f"{product}: no progress label for {tool}")
        return GENERIC
    return _FIELD.sub(lambda m: str(args.get(m.group(1), "")), tpl)


def public_event(product: str, e) -> dict | None:
    """The only path from the event log to a client."""
    d = e.data
    if e.kind == "completion":
        calls = d.get("calls") or []
        if not calls:
            return {"id": e.seq, "type": "result", "text": d.get("content") or ""}
        return {"id": e.seq, "type": "progress",
                "labels": [label(product, n, a) for _, n, a in calls]}
    if e.kind == "approval_requested":
        return {"id": e.seq, "type": "needs_input", "text": "Waiting for approval"}
    if e.kind in ("approved", "denied", "expired"):
        return {"id": e.seq, "type": "progress", "labels": [f"Approval {e.kind}"]}
    if e.kind in ("cancelled",):
        return {"id": e.seq, "type": "terminal", "status": "cancelled"}
    if e.kind in ("model_failed",):
        return {"id": e.seq, "type": "terminal", "status": "failed"}
    return None                       # tool results, policy, retrieval: never leave


async def stream(store, run_id: str, product: str, last_event_id: int = 0) -> list[dict]:
    """One pass of the SSE loop: everything after `last_event_id`, filtered."""
    out = []
    for e in await store.events(run_id):
        if e.seq > last_event_id and (p := public_event(product, e)) is not None:
            out.append(p)
    return out


def sse(events: list[dict]) -> str:
    return "".join(f"id: {e['id']}\ndata: {json.dumps(e, sort_keys=True)}\n\n" for e in events)


@dataclass
class Webhooks:
    """At least once, signed, with backoff for up to 24 hours."""
    key: bytes
    send: object                                  # (url, body, headers) -> status
    clock: object = time.time
    pending: list = field(default_factory=list)   # (first, due, attempt, url, body)
    given_up: list = field(default_factory=list)
    delivered: list = field(default_factory=list)

    def sign(self, body: bytes) -> str:
        return hmac.new(self.key, body, hashlib.sha256).hexdigest()

    def enqueue(self, url: str, event: dict) -> None:
        now = self.clock()
        self.pending.append((now, now, 0, url, json.dumps(event, sort_keys=True).encode()))

    def tick(self) -> int:
        now, keep, sent = self.clock(), [], 0
        for first, due, attempt, url, body in self.pending:
            if due > now:
                keep.append((first, due, attempt, url, body))
                continue
            status = self.send(url, body, {"x-signature": self.sign(body)})
            if 200 <= status < 300:
                self.delivered.append((url, body))
                sent += 1
            elif now - first < 86400:                      # give up after 24 hours
                keep.append((first, now + min(3600, 10 * 2 ** attempt), attempt + 1, url, body))
            else:
                self.given_up.append((url, body))
        self.pending = keep
        return sent


def receive(seen: set, ordered: list, body: bytes) -> None:
    """What a receiver does: drop duplicates by sequence number, keep order."""
    e = json.loads(body)
    if e["id"] in seen:
        return
    seen.add(e["id"])
    ordered.append(e)
    ordered.sort(key=lambda x: x["id"])
