"""repair.py: Chapter 40's repair cycle, small enough to run.

A repository whose test suite fails a scripted number of tests after each
patch, three tools over it, and the graph of Figure 40.2: write a patch, run
the tests, go round again until they pass, then open a pull request.

    repo = Repo(failing=(7, 4, 2, 0))
    g = repair_graph()
    gs = graph.drive(g, deps(repo))
"""
from __future__ import annotations

import json
import time
from collections import Counter

from durable import Capability, Effect, Outcome as Found, ToolPlane
from graph import ArtifactStore, GraphDeps, Loop, LoopGuard, REPAIR_PROGRESS, WorkerPool
from taskgraph import Criterion, TaskGraph
from tools import Tool, ToolRegistry

ISSUE = "the /orders endpoint returns 500 when the customer has no billing address"


class Repo:
    """`failing[k]` tests fail after the k-th patch; the last value repeats."""

    def __init__(self, failing=(7, 4, 2, 0), suite: int = 40, patch_cost: float = 0.10):
        self.failing, self.suite, self.patch_cost = list(failing), suite, patch_cost
        self.patches: list[dict] = []
        self.test_runs = 0
        self.prs: list[str] = []
        self.effects: Counter = Counter()
        self.seen_keys: dict[str, str] = {}

    def write_patch(self, issue: str, feedback=None, idempotency_key=None) -> str:
        if idempotency_key in self.seen_keys:
            return self.seen_keys[idempotency_key]
        self.patches.append({"issue": issue, "feedback": feedback})
        self.effects["write_patch"] += 1
        out = json.dumps({"patch": f"patch_{len(self.patches)}", "cost_usd": self.patch_cost})
        if idempotency_key:
            self.seen_keys[idempotency_key] = out
        return out

    def run_tests(self, patch: str) -> str:
        self.test_runs += 1
        k = min(int(patch.rsplit("_", 1)[1]) - 1, len(self.failing) - 1)
        return json.dumps({"test_result": {"failing": self.failing[k], "of": self.suite},
                           "cost_usd": 0.01})

    def open_pr(self, patch: str, idempotency_key=None) -> str:
        self.prs.append(patch)
        self.effects["open_pr"] += 1
        return json.dumps({"pr": 100 + len(self.prs)})


def plane(repo: Repo) -> ToolPlane:
    s = lambda required=None, **p: {"type": "object", "properties": p,
                                    "required": list(p) if required is None else required,
                                    "additionalProperties": False}
    registry = ToolRegistry([
        Tool("write_patch", "Write or revise the patch for an issue.",
             s(["issue"], issue={"type": "string"}, feedback={}), repo.write_patch),
        Tool("run_tests", "Run the suite against a patch.",
             s(patch={"type": "string"}), repo.run_tests),
        Tool("open_pr", "Open a pull request for a patch.",
             s(patch={"type": "string"}), repo.open_pr)])
    return ToolPlane(registry, effects={
        "write_patch": Effect(Effect.WRITE, idempotent_with_key=True),
        "run_tests": Effect(Effect.READ),
        "open_pr": Effect(Effect.DESTRUCTIVE)},
        verifiers={"open_pr": lambda rec: Found(bool(repo.prs),
                                                json.dumps({"pr": 100 + len(repo.prs)}))})


def deps(repo: Repo, pool_size: int = 4, **kw) -> GraphDeps:
    p = plane(repo)
    cap = Capability(run_id="run", principal="dev",
                     tools=frozenset(d["name"] for d in p.registry.definitions()),
                     resources=frozenset(), limits={}, expires_at=time.time() + 3600)
    return GraphDeps(tools=p, artifacts=ArtifactStore(), capability=cap,
                     pool=WorkerPool(pool_size), **kw)


def repair_graph(guard: LoopGuard | None = None) -> TaskGraph:
    from graph import graph_from_json
    g = graph_from_json({"root": "fix", "nodes": [
        {"id": "fix", "kind": "compound", "goal": f"fix: {ISSUE}"},
        {"id": "green", "parent": "fix", "kind": "compound",
         "goal": "make the test suite pass",
         "produces": [{"name": "patch", "kind": "file"},
                      {"name": "test_result", "kind": "record"}],
         "done_when": {"kind": "assertion", "expr": "test_result.failing == 0"}},
        {"id": "write", "parent": "green", "kind": "primitive", "tool": "write_patch",
         "goal": "write the patch, or revise it from the failures",
         "args": {"issue": ISSUE, "feedback": "${test_result?}"},
         "produces": [{"name": "patch", "kind": "file",
                       "schema": {"type": "string", "pattern": "^patch_"}}],
         "done_when": {"kind": "artifact_valid"}, "est_cost_usd": 0.10},
        {"id": "test", "parent": "green", "kind": "primitive", "tool": "run_tests",
         "goal": "run the tests", "args": {"patch": "${patch}"}, "consumes": ["patch"],
         "produces": [{"name": "test_result", "kind": "record",
                       "schema": {"type": "object", "required": ["failing"]}}],
         "done_when": {"kind": "artifact_valid"}, "est_cost_usd": 0.01},
        {"id": "pr", "parent": "fix", "kind": "primitive", "tool": "open_pr",
         "goal": "open a pull request", "args": {"patch": "${patch}"},
         "consumes": ["patch"], "depends_on": ["green"],
         "produces": [{"name": "pr", "kind": "value", "schema": {"type": "integer"}}],
         "done_when": {"kind": "artifact_valid"}, "est_cost_usd": 0.01}]})
    g.loops["green"] = Loop(
        until=Criterion("assertion", "test_result.failing == 0"),
        progress=REPAIR_PROGRESS,
        terminates_because=(
            "failing is a non-negative integer no larger than the suite, and the guard "
            "stops the loop after two passes that do not lower it"),
        guard=guard or LoopGuard())
    return g
