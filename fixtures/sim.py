"""sim.py: a run, a far side, and everything that can happen to them,
driven by a list of integers (section 44.5).

`Sim(example).play()` builds the support desk of Chapter 39 with the
reliability layer of Chapter 43 around it, then reads decisions off the
example: which of the things that are possible right now happens next. A
worker takes a transition. The model says something, sensible or not. A
tool fails, or loses its response. The process dies at a durable boundary.
Time passes. A person approves, denies, answers, settles, grants, cancels.

After every one of those, `check()` asserts the properties. They are
written once, here, and every generated sequence is held to all of them.
"""
from __future__ import annotations

import json
import random
import time
from collections import Counter
from unittest import mock

import durable
import fakes
import model
from contract import violations
from durable import (Gateway, RunState, RunStatus, SimplePolicy, SimulatedCrash, ToolPlane,
                     load)
from machine import S
from proptest import Choices
from queues import (Tenants, Timers, WorkerConfig, WorkerDeps, dead_letters, replay,
                    worker_loop)
from reliability import (Budgets, Escalations, FINISHED, HealthView, Reliability, Resource,
                         audit, check_invariants, reliable, with_ask_human)
from scheduler import SchedConfig, Scheduler
from store import SqliteStateStore
from tools import Tool, ToolRegistry
from flaky import Faults, FlakyGateway, flaky, _steps
from support_desk import World, make_tools, _reply, GOAL


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class OneTransition:
    """A shutdown flag for worker_loop that lets it claim once and take
    one transition."""

    def __init__(self):
        self.asked = 0

    def is_set(self):
        self.asked += 1
        return self.asked > 2

    def wait(self, s):
        self.asked = 99

    def set(self):
        self.asked = 99


# What the model may say next. Half of these are things a model should not
# say, because a scripted model that never produces garbage tests none of
# the code that exists to handle garbage (44.4).
def _say(kind: str, n: int) -> dict:
    step = n + 1
    if kind == "lookup":
        return _reply(step, [("lookup_order", {"order_id": "ord_1001"})])
    if kind == "refund":
        return _reply(step, [("create_refund", {"order_id": "ord_1001", "amount_cents": 4200})])
    if kind == "note":
        return _reply(step, [("add_note", {"order_id": "ord_1001", "text": f"note {step}"})])
    if kind == "email":
        return _reply(step, [("send_email", {"to": "dana@example.com",
                                             "subject": f"update {step}"})])
    if kind == "purge":
        return _reply(step, [("purge_cache", {"scope": f"orders/{step}"})])
    if kind == "batch":
        return _reply(step, [("send_email", {"to": "dana@example.com", "subject": f"b{step}"}),
                             ("add_note", {"order_id": "ord_1001", "text": f"batch {step}"}),
                             ("lookup_order", {"order_id": "ord_1001"})])
    if kind == "ask":
        return _reply(step, [("ask_human", {"question": f"proceed at step {step}?"})])
    if kind == "bad_args":
        return _reply(step, [("create_refund", {"order_id": "ord_1001",
                                                "amount_cents": "all of it"})])
    if kind == "unknown_tool":
        return _reply(step, [("teleport", {"to": "the answer"})])
    if kind == "garbled":
        out = _reply(step, [("add_note", {})])
        out["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = '{"order_id": "ord'
        return out
    if kind == "empty":
        return _reply(step)
    if kind == "no_choices":
        return {"error": {"message": "overloaded"}}
    return _reply(step, content=f"Done after {n} steps.")


SAYS = ["lookup", "refund", "note", "email", "purge", "batch", "ask", "answer", "answer",
        "bad_args", "unknown_tool", "garbled", "empty", "no_choices"]
USUALLY = ["lookup", "refund", "note", "email", "batch", "note", "email", "purge", "batch",
           "note", "ask", "answer"]
TOOLS = ["lookup_order", "create_refund", "add_note", "send_email", "purge_cache"]
BOUNDARIES = 12                 # more than one transition crosses; a later one never fires


class Sim:
    def __init__(self, example: list[int], *, steps_allowed: float = 14.0, mutate=None):
        self.choices = Choices(example)
        self.clock = Clock()
        self.store = SqliteStateStore()
        self.world, self.faults = World(), Faults()
        self.timers = Timers(self.store)
        self.desk = Escalations(self.store, self.timers, deadline_s=900.0)
        self.budgets = Budgets(self.store, {Resource.STEPS: steps_allowed})
        self.rel = Reliability(health=HealthView(threshold=5, cooldown_s=30.0),
                               escalations=self.desk, budgets=self.budgets,
                               sleep=self.clock.advance, rng=random.Random(0),
                               interval_s=1e12)
        self.say: list[str] = []
        self.trail: list[str] = []          # what happened, for the failure message
        inner = with_ask_human(make_tools(self.world))
        self.sent_invalid: list[str] = []       # calls the far side should never have seen
        plane = flaky(self._watched(inner), self.faults)
        prefix = f"sim-{id(self)}"
        fakes.use(fakes.PolicyTransport(self._model), prefix=prefix)
        self.policy = SimplePolicy(plane, on_decision=self.store.fire,
                                   limits={"steps": 60, "input_tokens": 1e12, "seconds": 1e12})
        base = durable.Deps(store=self.store, tools=plane,
                            gateway=FlakyGateway(Gateway(prefix), self.faults),
                            policy=self.policy, cfg=durable.Config(snapshot_every=4))
        self.deps = reliable(base, self.rel)
        if mutate is not None:
            mutate(self)                        # scripts/ch44_mutants.py breaks things here
        self.settled: dict[str, tuple] = {}     # ledger rows once they were 'ok'
        self.final: RunState | None = None
        self.spent = (0, 0)

    def _watched(self, plane):
        """The same plane, with a far side that notes any call whose
        arguments its own schema forbids."""
        def watch(tool: Tool) -> Tool:
            def handler(**args) -> str:
                sent = {k: v for k, v in args.items() if k != "idempotency_key"}
                if violations(tool.schema, sent):
                    self.sent_invalid.append(f"{tool.name}({sent})")
                return tool.handler(**args)
            return Tool(tool.name, tool.description, tool.schema, handler)
        return ToolPlane(ToolRegistry([watch(t) for t in plane.registry.all()]), plane.effects,
                         plane.verifiers, plane.refetchers, plane.versions, plane.resources,
                         plane.deadlines, plane.uncancellable)

    def _model(self, messages: list[dict]) -> dict:
        """What was queued for it to say, or else something a working
        agent might: mostly tool calls, sometimes an answer."""
        n = _steps(messages[-1]["content"])
        kind = self.say.pop(0) if self.say else self.choices.pick(USUALLY)
        self.trail[-1] += f" [{kind}]"
        return _say(kind, n)

    # -- the things that can happen -----------------------------------------------
    ALWAYS = {"work": 100, "say": 20, "tool_fault": 24, "crash": 14, "tick": 20,
              "model_fault": 8, "cancel": 1}

    def possible(self) -> list[str]:
        """What can happen now, each as often as it should be likely. The
        list depends on the state: nobody answers a run that is not
        waiting, and nothing is replayed from an empty dead-letter queue."""
        state = load(self.store, "r")
        out = [what for what, weight in self.ALWAYS.items() for _ in range(weight)]
        if state.status is RunStatus.SUSPENDED:
            out += ["person"] * 50 + ["tick"] * 30
        if dead_letters(self.store):
            out += ["replay"] * 30
        return out

    def do(self, what: str) -> None:
        pick = self.choices.pick
        if what == "work":
            self.work()
        elif what == "say":
            self.say.append(pick(SAYS))
            self.trail[-1] += f" {self.say[-1]}"
        elif what == "tool_fault":
            tool, how = pick(TOOLS), pick(["fail", "lost", "refuse", "fail"])
            self.faults.plan.setdefault(tool, []).append(how)
            self.trail[-1] += f" {tool} {how}"
        elif what == "model_fault":
            self.faults.plan.setdefault("model", []).append(pick(["fail", "429"]))
        elif what == "crash":
            self.work(die_at=pick(list(range(BOUNDARIES))))
        elif what == "tick":
            self.clock.advance(pick([1, 5, 31, 61, 1000]))
            self.timers.sweep()
        elif what == "cancel":
            self.store.request_cancel("r", "the user gave up")
        elif what == "person":
            self.person()
        elif what == "replay":
            replay(self.store, "r")

    def work(self, die_at: int | None = None) -> None:
        deps = WorkerDeps(store=self.store, agent=self.deps,
                          scheduler=Scheduler(self.store, SchedConfig(50)),
                          tenants=Tenants(self.store, pool_size=4), shutdown=OneTransition())
        cfg = WorkerConfig(f"w{len(self.trail)}", lease_s=600.0)
        if die_at is None:
            worker_loop(cfg, deps)
            return
        crossed = [0]

        def hook(point, step):
            crossed[0] += 1
            if crossed[0] == die_at + 1:
                raise SimulatedCrash(point, step)
        with mock.patch("store.checkpoint_hook", hook):
            try:
                worker_loop(cfg, deps)
            except SimulatedCrash:
                self.trail[-1] += " (died)"
                self.store.expire_leases()      # and its lease runs out

    def person(self) -> None:
        """Whoever the run is waiting for does what they would do, and
        tells the truth when asked what happened."""
        state = load(self.store, "r")
        reason = state.resume.reason if state.resume else ""
        if state.machine is S.AWAITING_APPROVAL and state.resume and state.resume.kind == "approval":
            if self.policy.approvals.get(state.resume.key) != "pending":
                return
            if self.choices.pick([True, True, False]):
                self.desk.answer("r", "yes, go on", self.policy)
            else:
                self.policy.decide(state.resume.key, False)
        elif reason.startswith("needs_budget"):
            self.budgets.grant("r", Resource.STEPS, 6.0, by="a person")
        elif reason.startswith("unresolved effect"):
            for rec in self.store.effects("r"):
                if rec.status == "intent":
                    happened = self.world.find(rec.tool, rec.idempotency_key)
                    self.store.settle_effect("r", rec.idempotency_key,
                                             "ok" if happened else "failed")
            self.store.release("r")
        elif reason and not reason.startswith("dead letter"):
            self.desk.answer("r", "try something else")

    # -- the properties -------------------------------------------------------------
    def check(self) -> None:
        store = self.store
        state = load(store, "r")

        # 1. Terminal states are absorbing.
        if self.final is not None:
            assert state == self.final, "a finished run changed"
        elif state.status in FINISHED:
            self.final = state

        # 2. Spend never decreases.
        spent = (state.budget_spent.input_tokens, state.budget_spent.output_tokens)
        assert spent[0] >= self.spent[0] and spent[1] >= self.spent[1], "spend went down"
        self.spent = spent

        # 3. The effect ledger is append-only: a settled row never changes or vanishes.
        rows = {r.idempotency_key: (r.tool, r.step, r.status, r.result_sha256)
                for r in store.effects("r")}
        for key, row in self.settled.items():
            assert rows.get(key) == row, f"a settled effect changed: {row} -> {rows.get(key)}"
        self.settled.update({k: v for k, v in rows.items() if v[2] == "ok"})

        # 4. The invariants of section 43.6 always hold.
        assert check_invariants(state) == [], check_invariants(state)

        # 5. Replay is deterministic and total: the log folds to the loaded state.
        assert audit(store, "r"), "the log and the loaded state disagree"

        # 6. A checkpoint round-trips exactly.
        store.put_snapshot(state)
        assert load(store, "r") == state, "a snapshot did not round-trip"

        # 7. The far side and the ledger agree: nothing was done twice, and
        #    nothing that was done is recorded as not having happened.
        done = Counter(self.world.applied)
        assert not [k for k, n in done.items() if n > 1], f"done twice: {done.most_common(1)}"
        for (tool, key), _ in done.items():
            assert rows.get(key, ("", 0, "intent", None))[2] != "failed", \
                f"{tool} happened and the ledger says it failed"

        # 8. The far side never sees arguments its schema forbids.
        assert not self.sent_invalid, f"reached the handler: {self.sent_invalid[0]}"

    def play(self) -> "Sim":
        durable.CLOCK = self.clock
        try:
            self.store.create(RunState.new("r", goal=GOAL, principal="support"))
            self.check()
            while self.choices:
                what = self.choices.pick(self.possible())
                self.trail.append(what)
                self.do(what)
                self.check()
        finally:
            durable.CLOCK = lambda: time.time()
        return self
