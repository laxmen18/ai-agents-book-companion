#!/usr/bin/env python3
"""Section 44.6.1: the regression cases, and how each was recorded.

    python3 scripts/ch44_regressions.py            # replay every case, report
    python3 scripts/ch44_regressions.py --record   # run the scenarios again and rewrite the cases

A case is a run that went wrong, exported from its event log by
regress.record(): what the model said, what the tools returned, what
happened from outside, and what must be true at the end. The three here
are the three defects in this repository that were found by a run going
wrong and not by a test written in advance.
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import durable                                              # noqa: E402
import fakes                                                # noqa: E402
import model                                                # noqa: E402
import regress                                              # noqa: E402
from durable import Gateway, RunState, SimplePolicy         # noqa: E402
from policies import from_transcript                        # noqa: E402
from queues import Tenants, Timers, WorkerConfig, WorkerDeps, worker_loop   # noqa: E402
from reliability import (Budgets, Escalations, Reliability, Resource, reliable,
                         with_ask_human)                    # noqa: E402
from scheduler import SchedConfig, Scheduler                # noqa: E402
from store import SqliteStateStore                          # noqa: E402
from flaky import Faults, asker, flaky                      # noqa: E402
from support_desk import GOAL, World, _reply, make_tools, refund_agent   # noqa: E402

CASES = HERE / "fixtures" / "regressions"


def _run(policy, *, limits=None, faults=None, then=()):
    """One scenario on the real runtime, to completion or to where it
    stops, with the outside events applied in order."""
    model.clear_routes()
    clock = regress._Clock()
    real, durable.CLOCK = durable.CLOCK, clock
    try:
        store, world, f = SqliteStateStore(), World(), Faults()
        f.plan.update(faults or {})
        plane = flaky(with_ask_human(make_tools(world)), f)
        fakes.use(fakes.PolicyTransport(policy), prefix="record")
        budgets = Budgets(store, limits) if limits else None
        rel = Reliability(escalations=Escalations(store, Timers(store)), budgets=budgets,
                          sleep=clock.advance)
        pol = SimplePolicy(plane, on_decision=store.fire)
        deps = reliable(durable.Deps(store=store, tools=plane, gateway=Gateway("record"),
                                     policy=pol), rel)
        store.create(RunState.new("r", goal=GOAL, principal="support"))

        def drain():
            for _ in range(20):
                worker_loop(WorkerConfig("recorder", lease_s=600.0), WorkerDeps(
                    store=store, agent=deps, scheduler=Scheduler(store, SchedConfig(50)),
                    tenants=Tenants(store, pool_size=4), shutdown=regress._UntilIdle()))
                clock.advance(5)
        drain()
        for event in then:
            if "grant" in event:
                budgets.grant("r", Resource(event["grant"][0]), event["grant"][1], by="recorder")
            drain()
        return store, plane
    finally:
        durable.CLOCK = real


def record_all() -> list[dict]:
    cases = []

    # REG-0001. Found 2026-10-06 by section 43.6's invariant check, run over
    # every state the suites produce.
    store, plane = _run(asker)
    cases.append(regress.record(
        store, "r", case_id="REG-0001", tools=plane,
        what_went_wrong="An approval was denied and the run, now FAILED, went on saying "
                        "which approval it was waiting for.",
        then=[{"decide": False}], must={"status": "failed", "invariants": True}))

    # REG-0002. Found the same way, the same day.
    then = [{"grant": ["steps", 10.0]}]
    store, plane = _run(from_transcript(refund_agent), limits={Resource.STEPS: 2.0}, then=then)
    cases.append(regress.record(
        store, "r", case_id="REG-0002", tools=plane, run_limits={"steps": 2.0},
        what_went_wrong="A run parked for a person, released and completed went on saying "
                        "what it had been waiting for.",
        then=then, must={"status": "completed", "invariants": True}))

    # REG-0003. Found 2026-10-06 by the property test of section 44.5, on
    # the 65th generated sequence. The refund landed and its response was
    # lost; the retry under the same key was refused; the model was told
    # the refund had been refused, and was free to ask for another.
    def one_refund(messages):
        n = len([m for m in messages if m["role"] == "assistant"])
        if n == 0:
            return _reply(1, [("create_refund", {"order_id": "ord_1001", "amount_cents": 4200})])
        return _reply(2, content="Refunded ord_1001.")
    lost_then_refused = {"create_refund": ["lost", "refuse"]}
    store, plane = _run(from_transcript(one_refund), faults=lost_then_refused)
    cases.append(regress.record(
        store, "r", case_id="REG-0003", tools=plane,
        faults={"create_refund": [
            {"raise": "create_refund: timed out waiting for the response"},
            "ERROR create_refund refused\nCAUSE the record is locked\nNEXT  try a different way"]},
        verified={"create_refund": True},
        what_went_wrong="A refund landed, its response was lost, and the retry was refused. "
                        "The model was told the refund had been refused.",
        must={"status": "completed", "never_told": "create_refund refused",
              "invariants": True}))
    return cases


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    if a.record:
        CASES.mkdir(parents=True, exist_ok=True)
        for case in record_all():
            (CASES / f"{case['id']}.json").write_text(
                json.dumps(case, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            print("recorded", case["id"])
    for path in sorted(CASES.glob("*.json")):
        case = json.loads(path.read_text(encoding="utf-8"))
        model.clear_routes()
        state, store = regress.replay(case)
        wrong = regress.verdict(case, state, store)
        print(f"{case['id']}  {'ok' if not wrong else 'REGRESSED: ' + '; '.join(wrong)}"
              f"   ({state.status.value}, step {state.step})")


if __name__ == "__main__":
    main()
