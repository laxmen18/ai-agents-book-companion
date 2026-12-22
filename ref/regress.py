"""regress.py: a failed run as a test case (section 44.6.1).

The event log of Chapter 39 already holds everything a run did: what the
model said, what each tool returned, what was decided from outside. So a
run that went wrong can be exported as a small JSON document and replayed
for ever after against the runtime as it now is.

    record(store, run_id, ...)   the case, from a run in a store
    replay(case)                 a fresh store, the recorded model, the
                                 recorded tool results, the recorded
                                 outside events; returns how it ended

What a replay proves: that the RUNTIME, given that trajectory, no longer
does what it did. It proves nothing about whether a model would produce
that trajectory again.
"""
from __future__ import annotations

import json
from typing import Any

import durable
import fakes
import model
from durable import Effect, Gateway, Outcome, RunState, SimplePolicy, ToolPlane, load
from model import ProviderA
from queues import Tenants, Timers, WorkerConfig, WorkerDeps, worker_loop
from reliability import (ASK_HUMAN, ASK_HUMAN_EFFECT, Budgets, Escalations, Reliability,
                         Resource, check_invariants, reliable)
from scheduler import SchedConfig, Scheduler
from store import SqliteStateStore
from tools import Tool, ToolRegistry, Transient


def record(store, run_id: str, *, case_id: str, what_went_wrong: str, tools: ToolPlane,
           then: list[dict] | None = None, must: dict | None = None,
           faults: dict[str, list] | None = None, verified: dict[str, bool] | None = None,
           run_limits: dict[str, float] | None = None) -> dict:
    """Export a run as a case. `faults` and `verified` are what the far
    side did that the log cannot show: calls that failed before anything
    was recorded, and what a verify would have found."""
    state = load(store, run_id)
    encode = ProviderA().encode_messages
    responses, observations = [], {}
    for e in store.events(run_id):
        if e.kind == "completion":
            message = encode([e.payload["message"]])[0]
            responses.append({"choices": [{"message": message,
                                           "finish_reason": e.payload.get("stop_reason", "stop")}],
                              "usage": {"prompt_tokens": e.payload.get("input_tokens", 0),
                                        "completion_tokens": e.payload.get("output_tokens", 0)}})
        elif e.kind == "tool_result":
            observations.setdefault(e.payload["tool"], []).append(
                store.blobs.get(e.payload["sha256"]))
    for tool, script in (faults or {}).items():      # what happened before the answers
        observations[tool] = list(script) + observations.get(tool, [])
    declared = {}
    for name in tools.registry and [t.name for t in tools.registry.all()]:
        e = tools._effect(name)
        declared[name] = {"class": e.klass, "idempotent": e.idempotent_with_key,
                          "approval": e.requires_approval, "verify": tools.has_verify(name),
                          "schema": tools.registry[name].schema}
    return {"id": case_id, "what_went_wrong": what_went_wrong,
            "goal": state.goal, "principal": state.principal,
            "responses": responses, "observations": observations, "tools": declared,
            "verified": verified or {}, "run_limits": run_limits or {},
            "then": then or [], "must": must or {"invariants": True}}


class _UntilIdle:
    def __init__(self):
        self.done = False

    def is_set(self):
        return self.done

    def wait(self, s):
        self.done = True

    def set(self):
        self.done = True


def _replay_tools(case: dict) -> ToolPlane:
    """Tools that return what was recorded, in the order it was recorded,
    and touch nothing. An entry {"raise": "why"} is a call that failed
    with nothing recorded; past the end of a script, the last entry
    repeats."""
    scripts = {name: list(script) for name, script in case["observations"].items()}

    def handler_for(name: str):
        def handler(**args) -> str:
            script = scripts.get(name) or [f"ERROR: {name} was not called in the recorded run"]
            entry = script.pop(0) if len(script) > 1 else script[0]
            if isinstance(entry, dict):
                raise Transient(entry["raise"])
            return entry
        return handler

    tools, effects, verifiers = [], {}, {}
    for name, d in case["tools"].items():
        tools.append(Tool(name, name, d["schema"], handler_for(name)))
        effects[name] = Effect(d["class"], idempotent_with_key=d["idempotent"],
                               requires_approval=d["approval"])
        if d["verify"]:
            verifiers[name] = lambda rec, n=name: Outcome(bool(case["verified"].get(n, False)))
    return ToolPlane(ToolRegistry(tools), effects=effects, verifiers=verifiers)


class _Clock:
    def __init__(self, t: float = 1_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def replay(case: dict) -> tuple[RunState, Any]:
    """Run the case against the runtime as it is now, on a clock of its
    own, so that a replay takes no time and gives the same result twice.
    Returns the final state and the store, for the test to assert on."""
    clock, real = _Clock(), durable.CLOCK
    durable.CLOCK = clock
    try:
        return _replay(case, clock)
    finally:
        durable.CLOCK = real


def _replay(case: dict, clock: _Clock) -> tuple[RunState, Any]:
    store = SqliteStateStore()
    timers = Timers(store)
    desk = Escalations(store, timers)
    limits = {Resource(k): v for k, v in case.get("run_limits", {}).items()}
    rel = Reliability(escalations=desk, budgets=Budgets(store, limits) if limits else None,
                      sleep=clock.advance)
    prefix = f"regress-{case['id']}"
    transport = fakes.ScriptedTransport([json.loads(json.dumps(r)) for r in case["responses"]])
    fakes.use(transport, prefix=prefix)
    plane = _replay_tools(case)
    policy = SimplePolicy(plane, on_decision=store.fire,
                          limits={"steps": 10_000, "input_tokens": 1e12, "seconds": 1e12})
    deps = reliable(durable.Deps(store=store, tools=plane, gateway=Gateway(prefix),
                                 policy=policy), rel)
    run_id = case["id"]
    store.create(RunState.new(run_id, goal=case["goal"], principal=case["principal"]))

    def drain():
        for _ in range(50):                 # a run put down with a delay is picked up again
            worker_loop(WorkerConfig("replayer", lease_s=600.0), WorkerDeps(
                store=store, agent=deps, scheduler=Scheduler(store, SchedConfig(50)),
                tenants=Tenants(store, pool_size=4), shutdown=_UntilIdle()))
            waiting = store.db.execute(
                "SELECT resume_at FROM runs WHERE run_id=? AND status='suspended' "
                "AND resume_at IS NOT NULL", (run_id,)).fetchone()
            if waiting is None:
                break
            clock.advance(max(0.0, waiting[0] - clock()) + 0.001)

    drain()
    for event in case["then"]:
        state = load(store, run_id)
        if "decide" in event:
            policy.decide(state.resume.key, bool(event["decide"]))
        elif "answer" in event:
            desk.answer(run_id, event["answer"], policy)
        elif "grant" in event:
            kind, amount = event["grant"]
            rel.budgets.grant(run_id, Resource(kind), float(amount), by="replay")
        elif "release" in event:
            store.release(run_id)
        drain()
    return load(store, run_id), store


def verdict(case: dict, state: RunState, store) -> list[str]:
    """Everything the case says must hold and does not. Empty is a pass."""
    must, wrong = case["must"], []
    if must.get("invariants", True) and (bad := check_invariants(state)):
        wrong.append("invariants: " + "; ".join(v.value for v in bad))
    if "status" in must and state.status.value != must["status"]:
        wrong.append(f"ended {state.status.value}, should have ended {must['status']}")
    if "status_not" in must and state.status.value == must["status_not"]:
        wrong.append(f"ended {state.status.value} again")
    if "never_told" in must:
        told = "\n".join(store.blobs.get(e.payload["sha256"]) or ""
                         for e in store.events(state.run_id) if e.kind == "tool_result")
        if must["never_told"] in told:
            wrong.append(f"the model was told {must['never_told']!r}")
    return wrong
