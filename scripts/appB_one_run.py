#!/usr/bin/env python3
"""Appendix B: the whole reference implementation, in one run.

    python3 scripts/appB_one_run.py

A refund task on the durable runtime (Chapter 39) with the reliability
layer on (Chapter 43). The process is killed after the refund has been
sent and before anything records that it was; a second worker picks the
run up. No network, no key: the model is a script and the far side is a
dictionary that counts what was done to it.
"""
import pathlib
import sys
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import fakes                                                    # noqa: E402
from durable import Deps, Gateway, RunState, RunStatus, SimplePolicy, kill_at, work   # noqa: E402
from policies import from_transcript                            # noqa: E402
from reliability import Reliability, audit, check_invariants, reliable   # noqa: E402
from store import SqliteStateStore                              # noqa: E402
from support_desk import GOAL, World, make_tools, refund_agent  # noqa: E402

RUN = "run-1"


def build(world: World, store: SqliteStateStore) -> Deps:
    tools = make_tools(world)                           # five tools, effects declared
    script = from_transcript(refund_agent)              # a model that is a function
    fakes.use(fakes.PolicyTransport(script))            # of what it is shown, prefix "fake"
    policy = SimplePolicy(tools, on_decision=store.fire)
    plain = Deps(store=store, tools=tools, gateway=Gateway("fake"), policy=policy)
    return reliable(plain, Reliability())               # the three wrappers of 43.10


def until_it_stops(deps: Deps, worker_id: str):
    """Claim the run and advance it until it is no longer running."""
    state = None
    for _ in range(50):
        got = work(deps, worker_id, RUN)
        if got is None:
            break
        state = got
        if state.status is not RunStatus.RUNNING:
            break
    return state


def ledger(store: SqliteStateStore) -> str:
    return ", ".join(f"{r.tool}: {r.status}" for r in store.effects(RUN))


def one_run() -> dict:
    world, store = World(), SqliteStateStore()          # in memory; give a path to keep it
    deps = build(world, store)
    store.create(RunState.new(RUN, goal=GOAL, principal="support"))

    with kill_at("after_effect_before_outcome", step=2):    # the refund is out; nothing says so
        until_it_stops(deps, "worker-a")
    crashed = ledger(store)

    store.expire_leases()                               # the dead worker's claim lapses
    state = until_it_stops(deps, "worker-b")
    return {
        "ledger after the crash": crashed,
        "status": state.status.value,
        "answer": state.answer,
        "steps": state.step,
        "events": len(list(store.events(RUN))),
        "ledger": ledger(store),
        "far side": ", ".join(f"{tool} x{n}" for tool, n in
                              Counter(tool for tool, _ in world.applied).items()),
        "invariants broken": len(check_invariants(state)),
        "log folds to the state": bool(audit(store, RUN)),
    }


def main() -> None:
    for what, value in one_run().items():
        print(f"{what:<24} {value}")


if __name__ == "__main__":
    main()
