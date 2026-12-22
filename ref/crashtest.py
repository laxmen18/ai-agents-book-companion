"""crashtest.py: section 39.8's failure-injection test and what it stands on.

test_resumption_at_every_boundary is printed in the book. The five helpers
it calls are here: a Task bundles a goal, a scripted model and a far side;
a store carries one run of it; a crash is a SimulatedCrash raised at a named
boundary and a resume is another worker claiming the run once its lease has
run out.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

import fakes
import model
from durable import (KILL_POINTS, Config, Deps, Gateway, RunState, RunStatus, SimplePolicy,
                     kill_at, work)

RUN_ID = "run_under_test"


@dataclass
class Task:
    goal: str
    policy: Callable[[list[dict]], dict]            # the scripted model
    make_world: Callable[[], Any]
    make_tools: Callable[[Any], Any]
    cfg: Config = field(default_factory=Config)

    def deps(self, store) -> Deps:
        if not hasattr(store, "far_side"):          # one far side per store
            store.far_side = self.make_world()
        tools = self.make_tools(store.far_side)
        prefix = f"fake-{id(self)}"
        fakes.use(fakes.PolicyTransport(self.policy), prefix=prefix)
        return Deps(store=store, tools=tools, gateway=Gateway(prefix),
                    policy=SimplePolicy(tools, on_decision=store.fire), cfg=self.cfg)

    def world(self, store):
        return store.far_side


@dataclass
class Finished:
    run_id: str
    answer: str | None
    steps: int
    status: RunStatus
    effects: list
    world: Any
    store: Any = None


def _finished(task: Task, store, state) -> Finished:
    return Finished(state.run_id, state.answer, state.step, state.status,
                    store.effects(state.run_id), task.world(store), store)


def _drive(task: Task, store, worker_id: str):
    deps = task.deps(store)
    state = None
    for _ in range(50):
        got = work(deps, worker_id, RUN_ID)
        if got is None:
            break
        state = got
        if state.status is not RunStatus.RUNNING:
            break
    return state


def run_to_completion(task: Task, store) -> Finished:
    task.deps(store)
    store.create(RunState.new(RUN_ID, goal=task.goal, principal="support"))
    return _finished(task, store, _drive(task, store, "worker-a"))


def run_until_killed(task: Task, store) -> None:
    """Runs to completion unless the armed kill point is reached, in which
    case SimulatedCrash propagates to kill_at with nothing tidied up."""
    task.deps(store)
    store.create(RunState.new(RUN_ID, goal=task.goal, principal="support"))
    _drive(task, store, "worker-a")


def resume_to_completion(task: Task, store) -> Finished:
    """Another worker, after the dead one's lease has expired."""
    from durable import load
    store.expire_leases()
    state = _drive(task, store, "worker-b") or load(store, RUN_ID)
    return _finished(task, store, state)


def effect_multiset(run: Finished) -> Counter:
    """What the far side says was done, with multiplicity. Not the ledger:
    a second send the ledger never recorded is exactly what this must catch."""
    return Counter(tool for tool, _ in run.world.applied)


def no_effect_recorded_twice(store, run_id: str) -> bool:
    done = [(r.step, r.tool, r.fingerprint) for r in store.effects(run_id) if r.status == "ok"]
    return len(done) == len(set(done))


def test_resumption_at_every_boundary(task, store_factory):
    """For each kill point, for each step: kill the process there, resume,
    and assert the run completes with exactly the effects a clean run had."""
    clean = run_to_completion(task, store_factory())
    for point in KILL_POINTS:
        for step in range(1, clean.steps + 1):
            store = store_factory()
            with kill_at(point, step):
                run_until_killed(task, store)
            resumed = resume_to_completion(task, store)

            assert resumed.answer == clean.answer, (point, step)
            # The real assertion: what the far side saw, exactly as in a clean run.
            assert effect_multiset(resumed) == effect_multiset(clean), (point, step)
            assert no_effect_recorded_twice(store, resumed.run_id), (point, step)


# --- beyond the printed test: kill at the n-th boundary crossed, repeatedly ---------------
def count_boundaries(task: Task, store_factory) -> list[tuple[str, int]]:
    """Every durable boundary a clean run crosses, in order."""
    from unittest import mock
    crossed: list[tuple[str, int]] = []
    with mock.patch("store.checkpoint_hook", lambda point, step: crossed.append((point, step))):
        run_to_completion(task, store_factory())
    return crossed


def run_with_crashes(task: Task, store, kills: list[int]) -> Finished:
    """Start the run, crash it at the kills[0]-th boundary it crosses, resume
    and crash that attempt at its kills[1]-th boundary, and so on; then
    resume to completion with no further crashes."""
    from unittest import mock
    from durable import SimulatedCrash, checkpoint_hook as real_hook

    def killer(n: int):
        seen = [0]

        def hook(point, step):
            seen[0] += 1
            if seen[0] == n + 1:
                raise SimulatedCrash(point, step)
        return hook

    for attempt, n in enumerate(kills):
        with mock.patch("store.checkpoint_hook", killer(n)):
            try:
                if attempt == 0:
                    run_until_killed(task, store)
                else:
                    store.expire_leases()
                    _drive(task, store, f"worker-{attempt}")
            except SimulatedCrash:
                pass
    with mock.patch("store.checkpoint_hook", real_hook):
        return resume_to_completion(task, store)
