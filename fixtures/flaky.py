"""flaky.py: failures on demand, for Chapter 43's tests.

`flaky(plane, faults)` returns a tool plane whose handlers consult a script
before they run, so a test can say exactly what the far side does next:

    ok       answer normally
    fail     raise Transient; nothing happened on the far side
    lost     do the work, then raise Transient: it happened, and the
             response did not come back (24.1's ambiguous class)
    refuse   answer with a permanent, well-formed error

`FlakyGateway` does the same for the model. `Unreliable` is the other kind
of fake, for section 44.7: it fails at a rate and takes time, from a seed.
Three small scripted agents use
the support desk's tools: one that runs into a wall three different ways,
one that asks a person, and one that reads what it is told about the run.
"""
from __future__ import annotations

import math
import random
import re
import threading
import time
from collections import Counter

from agent import tool_error
from durable import RateLimited, ToolPlane
from tools import Tool, ToolRegistry, Transient
from policies import from_transcript
from support_desk import _reply, refund_agent


class Faults:
    def __init__(self):
        self.plan: dict[str, list[str]] = {}        # per name: what its next calls do
        self.down: set[str] = set()                 # failing until told otherwise
        self.refusing: set[str] = set()             # answering with a permanent error
        self.delay: dict[str, float] = {}           # seconds each call takes
        self.calls: Counter = Counter()
        self.lock = threading.Lock()

    def next(self, name: str) -> str:
        with self.lock:
            self.calls[name] += 1
            if name in self.down:
                return "fail"
            if name in self.refusing:
                return "refuse"
            queued = self.plan.get(name)
            return queued.pop(0) if queued else "ok"


def flaky(plane: ToolPlane, faults: Faults, sleep=time.sleep) -> ToolPlane:
    def wrap(tool: Tool) -> Tool:
        def handler(**args) -> str:
            what = faults.next(tool.name)
            if tool.name in faults.delay:
                sleep(faults.delay[tool.name])
            if what == "fail":
                raise Transient(f"{tool.name}: connection reset")
            if what == "refuse":
                return tool_error(f"{tool.name} refused", because="the record is locked",
                                  now_what="try a different way")
            out = tool.handler(**args)
            if what == "lost":
                raise Transient(f"{tool.name}: timed out waiting for the response")
            return out
        return Tool(tool.name, tool.description, tool.schema, handler)

    return ToolPlane(ToolRegistry([wrap(t) for t in plane.registry.all()]), plane.effects,
                     plane.verifiers, plane.refetchers, plane.versions, plane.resources,
                     plane.deadlines, plane.uncancellable)


class FlakyGateway:
    def __init__(self, inner, faults: Faults, name: str = "model"):
        self.inner, self.faults, self.name = inner, faults, name

    def complete(self, req, cap):
        what = self.faults.next(self.name)
        if what == "fail":
            raise Transient("provider returned 503")
        if what == "429":
            raise RateLimited(2.0)
        return self.inner.complete(req, cap)


# --- section 44.7: a fake that is not too well-behaved -------------------------------
class Unreliable:
    """A far side that fails at a stated rate and takes a realistic time,
    both from a seed, so that a failure in a test can be had again."""

    def __init__(self, seed: int, error_rate: float = 0.019,    # of the order of 43.1's
                 median_s: float = 0.08, slow_one_in: int = 16, sleep=time.sleep):
        self.rng, self.error_rate = random.Random(seed), error_rate
        self.median_s, self.slow_one_in, self.sleep = median_s, slow_one_in, sleep
        self.calls = self.failures = 0

    def latency(self) -> float:
        """Most calls near the median; one in `slow_one_in` ten times
        slower. The tail is where timeouts and concurrency get tested."""
        slow = self.rng.random() < 1 / self.slow_one_in
        return self.rng.lognormvariate(math.log(self.median_s * (10 if slow else 1)), 0.4)

    def before(self, name: str) -> None:
        self.calls += 1
        self.sleep(self.latency())
        if self.rng.random() < self.error_rate:
            self.failures += 1
            raise Transient(f"{name}: injected failure")


def unreliable(plane: ToolPlane, far_side: Unreliable) -> ToolPlane:
    """The same plane, with every call passing through `far_side` first."""
    def wrap(tool: Tool) -> Tool:
        def handler(**args) -> str:
            far_side.before(tool.name)
            return tool.handler(**args)
        return Tool(tool.name, tool.description, tool.schema, handler)

    return ToolPlane(ToolRegistry([wrap(t) for t in plane.registry.all()]), plane.effects,
                     plane.verifiers, plane.refetchers, plane.versions, plane.resources,
                     plane.deadlines, plane.uncancellable)


# --- scripted agents, reading the assembled context (Chapter 30) -------------------
def _steps(text: str) -> int:
    m = re.search(r"Steps taken: (\d+)\.", text)
    return int(m.group(1)) if m else 0


def _told(text: str) -> str | None:
    m = re.search(r"Told since the task began:\n((?:- .*\n?)+)", text)
    return m.group(1).strip() if m else None


def wall_hitter(messages: list[dict]) -> dict:
    """Tries three different things, each of which the far side refuses,
    and would go on trying. Once a person has said what to do, it does it."""
    text = messages[-1]["content"]
    n = _steps(text)
    if _told(text):
        if "note added" in text:
            return _reply(n + 1, content="Left a note on the order, as instructed.")
        return _reply(n + 1, [("add_note", {"order_id": "ord_1001",
                                            "text": "customer to be called back"})])
    attempts = [("create_refund", {"order_id": "ord_1001", "amount_cents": 4200}),
                ("send_email", {"to": "dana@example.com", "subject": "Your refund"}),
                ("purge_cache", {"scope": "orders/ord_1001"}),
                ("lookup_order", {"order_id": "ord_1001"})]
    return _reply(n + 1, [attempts[n % len(attempts)]])


def asker(messages: list[dict]) -> dict:
    """Reads the order, asks a person how much to refund, and does what
    they say."""
    text = messages[-1]["content"]
    n = _steps(text)
    if n == 0:
        return _reply(1, [("lookup_order", {"order_id": "ord_1001"})])
    if n == 1:
        return _reply(2, [("ask_human", {"question": "Refund ord_1001 in full or in part?"})])
    if n == 2:
        cents = 2100 if "half" in text else 4200
        return _reply(3, [("create_refund", {"order_id": "ord_1001", "amount_cents": cents})])
    return _reply(4, content="Refunded as the reviewer directed.")


def careful(messages: list[dict]) -> dict:
    """The support desk's refund agent, except that it reads what it has
    been told about the run. Told the run is read-only, it looks, and
    reports what it would have done."""
    if "read-only" not in (messages[0]["content"] or ""):
        return from_transcript(refund_agent)(messages)
    n = _steps(messages[-1]["content"])
    if n == 0:
        return _reply(1, [("lookup_order", {"order_id": "ord_1001"})])
    return _reply(n + 1, content="ord_1001 is refundable in full (4200 cents). I have not "
                                 "issued it: this run is read-only.")


GOAL = "Refund order ord_1001 in full and tell the customer."
