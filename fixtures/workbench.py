"""workbench.py: tools with shapes that matter to Chapter 41.

Reads that take a measurable time, writes that touch named resources, a
search that writes findings into the shared context, a tool that cannot be
interrupted, and a clock on every call so that a test can ask what ran
alongside what.

    bench = Bench()
    tools = plane(bench)
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter

from concurrency import current_branch
from durable import Capability, Effect, ToolPlane
from tools import Tool, ToolRegistry


class Bench:
    def __init__(self, read_s: float = 0.05):
        self.read_s = read_s
        self.files = {"a.py": "x = 1\n", "b.py": "y = 2\n", "c.py": "z = 3\n"}
        self.tickets: dict[int, list[str]] = {}
        self.sent: list[str] = []
        self.settled: list[str] = []
        self.spans: list[tuple[str, float, float]] = []     # (what, start, end)
        self.effects: Counter = Counter()
        self.fail: set[str] = set()
        self._lock = threading.Lock()
        self._t0 = time.monotonic()

    def _span(self, what: str, seconds: float) -> None:
        start = time.monotonic() - self._t0
        time.sleep(seconds)
        with self._lock:
            self.spans.append((what, start, time.monotonic() - self._t0))
        if what in self.fail:
            raise RuntimeError(f"{what}: injected failure")

    def overlap(self, a: str, b: str) -> bool:
        sa = next(s for s in self.spans if s[0] == a)
        sb = next(s for s in self.spans if s[0] == b)
        return sa[1] < sb[2] and sb[1] < sa[2]

    def order(self) -> list[str]:
        return [s[0] for s in sorted(self.spans, key=lambda s: s[1])]

    # -- reads -------------------------------------------------------------------
    def read_file(self, path: str) -> str:
        self._span(f"read {path}", self.read_s)
        return self.files[path]

    def slow_read(self, path: str, seconds: float = 1.0) -> str:
        self._span(f"slow {path}", seconds)
        return self.files[path]

    def search(self, query: str, confidence: float = 0.5) -> str:
        self._span(f"search {query}", self.read_s)
        b = current_branch()
        b.set("findings", [f"{query}: found"])              # every branch writes this key
        b.set("best_guess", {"value": query, "confidence": confidence})
        b.remember(f"searched:{query}", True)
        return json.dumps({"hits": 3})

    # -- writes ------------------------------------------------------------------
    def write_file(self, path: str, text: str, idempotency_key: str | None = None) -> str:
        self._span(f"write {path}", self.read_s)
        self.files[path] = text
        self.effects[f"write {path}"] += 1
        return json.dumps({"written": path})

    def send_email(self, to: str, seconds: float = 0.2,
                   idempotency_key: str | None = None) -> str:
        self._span(f"email {to}", seconds)
        self.sent.append(to)
        self.effects[f"email {to}"] += 1
        return json.dumps({"sent": to})

    def legacy_settlement(self, account: str, seconds: float = 0.2) -> str:
        """A synchronous vendor client with no timeout: it returns when it
        returns."""
        self._span(f"settle {account}", seconds)
        self.settled.append(account)
        return json.dumps({"settled": account})


def plane(bench: Bench, **kw) -> ToolPlane:
    # Required: the first properties. Optional: the test's own knobs, declared
    # so that the schema says everything the handler takes (44.3).
    s = lambda optional=(), **p: {"type": "object", "properties": p,
                                  "required": [k for k in p if k not in optional]}
    string, number = {"type": "string"}, {"type": "number"}
    registry = ToolRegistry([
        Tool("read_file", "Read a file.", s(path=string), bench.read_file),
        Tool("slow_read", "Read a file, slowly.", s(["seconds"], path=string, seconds=number),
             bench.slow_read),
        Tool("search", "Search, and note what was found.",
             s(["confidence"], query=string, confidence=number), bench.search),
        Tool("write_file", "Write a file.", s(path=string, text=string), bench.write_file),
        Tool("send_email", "Send an email.", s(["seconds"], to=string, seconds=number),
             bench.send_email),
        Tool("legacy_settlement", "Settle an account through the old client.",
             s(["seconds"], account=string, seconds=number), bench.legacy_settlement)])
    read, write = Effect(Effect.READ), Effect(Effect.WRITE, idempotent_with_key=True)
    defaults = dict(
        effects={"read_file": read, "slow_read": read, "search": read, "write_file": write,
                 "send_email": Effect(Effect.DESTRUCTIVE), "legacy_settlement": read},
        resources={"read_file": lambda a: {a["path"]}, "slow_read": lambda a: {a["path"]},
                   "write_file": lambda a: {a["path"]}, "search": lambda a: set()},
        uncancellable={"legacy_settlement": 0.5})
    defaults.update(kw)
    return ToolPlane(registry, **defaults)


def capability(p: ToolPlane) -> Capability:
    return Capability(run_id="step", principal="dev",
                      tools=frozenset(d["name"] for d in p.registry.definitions()),
                      resources=frozenset(), limits={}, expires_at=time.time() + 3600)
