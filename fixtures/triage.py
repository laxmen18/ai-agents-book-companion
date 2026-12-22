"""triage.py: a fourteen-node support-triage graph, for section 40.6.1.

Every tool is a pure function of its arguments, so that what a restart
re-executes depends only on content keys: the same inputs always give the
same bytes. Thirteen nodes read; the last one posts a note, which is an
effect and therefore never reused.

    world = Desk()
    g = triage_graph()
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter

from durable import Capability, Effect, ToolPlane
from graph import graph_from_json
from taskgraph import TaskGraph
from tools import Tool, ToolRegistry

TICKET = "T-4471"

# What each tool stands for. `model` marks the ones a real deployment backs
# with a model call; the split is what makes a restart's saving visible.
TOOLS = {
    "load_ticket":    {"model": False, "reads": []},
    "classify":       {"model": True,  "reads": ["ticket"]},
    "extract":        {"model": True,  "reads": ["ticket"]},
    "search_kb":      {"model": False, "reads": ["entities"]},
    "search_history": {"model": False, "reads": ["entities"]},
    "fetch_account":  {"model": False, "reads": ["entities"]},
    "rerank":         {"model": True,  "reads": ["kb_hits", "history_hits"]},
    "entitlement":    {"model": False, "reads": ["account", "category"]},
    "similar":        {"model": False, "reads": ["category", "entities"]},
    "diagnose":       {"model": True,  "reads": ["ranked", "similar_cases"]},
    "steps":          {"model": True,  "reads": ["diagnosis", "entitlements"]},
    "risk":           {"model": True,  "reads": ["steps_draft", "account"]},
    "summarise":      {"model": True,  "reads": ["diagnosis", "steps_draft", "risk_flags"]},
}


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]


class Desk:
    """Counts what was really executed. `versions` lets a test ship a new
    version of one tool."""

    def __init__(self):
        self.executed: Counter = Counter()
        self.notes: list[str] = []
        self.versions: dict[str, str] = {}

    def pure(self, name: str):
        def tool(**args) -> str:
            self.executed[name] += 1
            if name == "search_kb":                 # the query is normalised, so a
                args = {k: v.strip().lower() if isinstance(v, str) else v   # fixed typo
                        for k, v in args.items()}   # in its casing changes nothing
            return json.dumps({"value": f"{name}:{_digest(name, args)}"})
        return tool

    def post_note(self, summary: dict, idempotency_key: str | None = None) -> str:
        self.executed["post_note"] += 1
        self.notes.append(summary)
        return json.dumps({"note_id": len(self.notes)})


def plane(desk: Desk) -> ToolPlane:
    anything = {"type": "object"}
    tools = [Tool(name, f"{name} (pure)", anything, desk.pure(name)) for name in TOOLS]
    tools.append(Tool("post_note", "Post the summary on the ticket.",
                      {"type": "object", "properties": {"summary": {"type": "object"}},
                       "required": ["summary"]}, desk.post_note))
    effects = {name: Effect(Effect.READ) for name in TOOLS}
    effects["post_note"] = Effect(Effect.WRITE, idempotent_with_key=True)
    return ToolPlane(ToolRegistry(tools), effects=effects, versions=desk.versions)


def capability(p: ToolPlane, run_id: str = "run") -> Capability:
    return Capability(run_id=run_id, principal="support",
                      tools=frozenset(d["name"] for d in p.registry.definitions()),
                      resources=frozenset(), limits={}, expires_at=time.time() + 3600)


_ARTIFACT = {"load_ticket": "ticket", "classify": "category", "extract": "entities",
             "search_kb": "kb_hits", "search_history": "history_hits",
             "fetch_account": "account", "rerank": "ranked", "entitlement": "entitlements",
             "similar": "similar_cases", "diagnose": "diagnosis", "steps": "steps_draft",
             "risk": "risk_flags", "summarise": "summary"}

_ARGS = {"load_ticket": {"id": TICKET}, "search_kb": {"query": "billing address null"},
         "summarise": {"prompt": "Summarise for the on-call engineer."}}


def triage_graph() -> TaskGraph:
    nodes = [{"id": "triage", "kind": "compound", "goal": f"triage ticket {TICKET}"}]
    for name, spec in TOOLS.items():
        args = dict(_ARGS.get(name, {}))
        args.update({a: "${%s}" % a for a in spec["reads"]})
        nodes.append({"id": name, "parent": "triage", "kind": "primitive", "tool": name,
                      "goal": name.replace("_", " "), "args": args, "consumes": spec["reads"],
                      "produces": [{"name": _ARTIFACT[name], "kind": "value"}],
                      "done_when": {"kind": "artifact_valid"},
                      "est_cost_usd": 0.03 if spec["model"] else 0.002})
    nodes.append({"id": "post", "parent": "triage", "kind": "primitive", "tool": "post_note",
                  "goal": "post the summary on the ticket", "args": {"summary": "${summary}"},
                  "consumes": ["summary"], "produces": [{"name": "note", "kind": "record"}],
                  "done_when": {"kind": "artifact_valid"}, "est_cost_usd": 0.001})
    return graph_from_json({"root": "triage", "nodes": nodes})
