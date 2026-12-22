"""Chapter 43: retries at one layer and a budget on them, breakers the model
can see, bulkheads, the budget hierarchy, invariants and repair from the
log, the capability ladder, escalation with a deadline, and wasted spend."""
import asyncio
import json
import random
import threading
import time
import types
import unittest

from tests import _path  # noqa: F401
import model
import fakes
import durable
import reliability
from durable import (Capability, Effect, Gateway, RateLimited, RunState, RunStatus, SimplePolicy,
                     ToolPlane, load)
from machine import S
from model import Message, ToolCall
from queues import (DLQReason, SystemHealth, Tenants, Timers, WorkerConfig, WorkerDeps,
                    dead_letters, worker_loop)
from reliability import (ASK_HUMAN, Allowance, Ambiguous, Breaker, BreakerState, BudgetStack, Budgets,
                         Bulkheads, CorruptState, DeadlineExceeded, DegradationController,
                         Escalations, FALLBACK, GuardedPlane, HealthView, Mode, NotHedgeable,
                         PRIMARY, Reliability, Resource, RetryBudget, RollingCount, Unrecoverable,
                         Violation, admit_reliably, audit, available_tools, check_invariants,
                         default_caps, fold, hedged, lift_quarantine, out_of_ideas,
                         read_only_runs, readable_events, recover, reliable, run_spend,
                         unavailable_note, wasted_spend, with_ask_human, with_retry, worth_asking)
from scheduler import SchedConfig, Scheduler
from store import SqliteStateStore
from tools import Tool, ToolRegistry, Transient
from crashtest import Task
from policies import from_transcript
from support_desk import World, make_tools, refund_agent, GOAL
from flaky import Faults, FlakyGateway, asker, careful, flaky, wall_hitter


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class Virtual(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        durable.CLOCK = self.clock

    def tearDown(self):
        durable.CLOCK = lambda: time.time()


# ---------------------------------------------------------------------------
class OneCall(unittest.TestCase):
    """24.2.2's loop, which 43.3.1 says to have exactly once."""

    def setUp(self):
        self.t, self.slept = 0.0, []
        fake = types.SimpleNamespace(monotonic=lambda: self.t, sleep=self.sleep)
        self._time, reliability.time = reliability.time, fake
        self._random, reliability.random = reliability.random, random.Random(7)

    def tearDown(self):
        reliability.time, reliability.random = self._time, self._random

    def sleep(self, s):
        self.slept.append(s)
        self.t += s

    def failing(self, n, retry_after=None):
        calls = []

        def fn():
            calls.append(self.t)
            if len(calls) <= n:
                raise Transient("503", retry_after=retry_after)
            return "ok"
        return fn, calls

    def test_retries_with_full_jitter_and_returns(self):
        fn, calls = self.failing(2)
        self.assertEqual(with_retry(fn, deadline=100.0), "ok")
        self.assertEqual(len(calls), 3)
        self.assertTrue(0 <= self.slept[0] <= 0.25 and 0 <= self.slept[1] <= 0.5)

    def test_the_servers_advice_wins_over_the_formula(self):
        fn, _ = self.failing(1, retry_after=3.0)
        with_retry(fn, deadline=100.0)
        self.assertEqual(self.slept, [3.0])

    def test_the_last_attempt_raises_and_does_not_sleep(self):
        fn, calls = self.failing(5)
        with self.assertRaises(Transient):
            with_retry(fn, deadline=100.0)
        self.assertEqual((len(calls), len(self.slept)), (3, 2))

    def test_the_sleep_is_clamped_to_the_deadline_and_then_it_stops(self):
        fn, calls = self.failing(5, retry_after=30.0)
        with self.assertRaises(DeadlineExceeded):
            with_retry(fn, deadline=10.0)
        self.assertEqual(self.slept, [10.0])        # not 30: nobody sleeps past their deadline
        self.assertEqual(len(calls), 1)

    def test_layers_multiply(self):
        """43.3.1: three attempts at each of three layers is twenty-seven
        requests for one step, and with a fourth layer of two, fifty-four."""
        sent = []

        def provider():
            sent.append(1)
            raise Transient("503")

        def layer(inner, attempts=3):
            return lambda: with_retry(inner, attempts=attempts, deadline=1e9)

        with self.assertRaises(Transient):
            layer(layer(layer(provider)))()
        self.assertEqual(len(sent), 27)
        sent.clear()
        with self.assertRaises(Transient):
            layer(layer(layer(layer(provider))), attempts=2)()
        self.assertEqual(len(sent), 54)


class RetryBudgets(Virtual):
    def test_a_rolling_count_forgets(self):
        c = RollingCount(60.0)
        c.inc(); self.clock.advance(30); c.inc(2)
        self.assertEqual(c.value(), 3)
        self.clock.advance(31)
        self.assertEqual(c.value(), 2)
        self.clock.advance(30)
        self.assertEqual(c.value(), 0)

    def test_retries_are_a_fraction_of_successes(self):
        b = RetryBudget(ratio=0.10)
        for _ in range(500):
            b.succeeded()
        self.assertEqual(sum(b.allow() for _ in range(200)), 50)

    def test_in_a_total_outage_the_retry_load_collapses(self):
        """Per-call counts triple the load when everything is failing. The
        budget lets ten through and then nothing, until something succeeds."""
        b = RetryBudget()
        self.assertEqual(sum(b.allow() for _ in range(1_000)), 10)
        self.clock.advance(61)                       # the window turns over
        self.assertEqual(sum(b.allow() for _ in range(1_000)), 10)

    def test_per_call_counts_do_not_do_this(self):
        failing_calls, attempts = 1_000, 3
        self.assertEqual(failing_calls * (attempts - 1), 2_000)      # the retries a count allows


# ---------------------------------------------------------------------------
class Breakers(Virtual):
    def test_closed_open_half_open(self):
        b = Breaker(threshold=3, cooldown_s=60)
        for _ in range(2):
            b.record(False)
        self.assertIs(b.state, BreakerState.CLOSED)
        b.record(True)                               # failures in a row, not in total
        for _ in range(3):
            b.record(False)
        self.assertIs(b.state, BreakerState.OPEN)
        self.assertFalse(b.allow())
        self.assertEqual(b.retry_in(), 60)
        self.clock.advance(60)
        self.assertIs(b.state, BreakerState.HALF_OPEN)
        self.assertTrue(b.allow())                   # one probe
        self.assertFalse(b.allow())                  # and only one
        b.record(False)                              # the probe failed: open again, from now
        self.assertIs(b.state, BreakerState.OPEN)
        self.clock.advance(60)
        self.assertTrue(b.allow())
        b.record(True)
        self.assertIs(b.state, BreakerState.CLOSED)

    def test_a_probe_that_never_reports_does_not_hold_the_breaker_forever(self):
        b = Breaker(threshold=1, cooldown_s=60)
        b.record(False)
        self.clock.advance(60)
        self.assertTrue(b.allow())                   # the prober then dies
        self.clock.advance(59)
        self.assertFalse(b.allow())
        self.clock.advance(1)
        self.assertTrue(b.allow())


class Budget(unittest.TestCase):
    def stack(self):
        tenant = Allowance("tenant", {Resource.USD: 100.0}, spent={Resource.USD: 99.0})
        run = Allowance("run", {Resource.USD: 5.0, Resource.STEPS: 40})
        return tenant, BudgetStack([Allowance("global", {Resource.USD: 10_000.0}), tenant]).child(run)

    def test_a_child_is_never_given_more_than_its_parent_has_left(self):
        tenant, stack = self.stack()
        self.assertEqual(stack.levels[-1].limits[Resource.USD], 1.0)     # asked for 5
        self.assertEqual(stack.levels[-1].limits[Resource.STEPS], 40)    # nobody above limits steps
        self.assertEqual(stack.remaining(Resource.USD), 1.0)
        self.assertEqual(stack.remaining(Resource.SECONDS), float("inf"))

    def test_and_a_sibling_spending_shrinks_it_afterwards(self):
        tenant, stack = self.stack()
        tenant.spent[Resource.USD] = 99.6            # another run of the same tenant
        self.assertAlmostEqual(stack.remaining(Resource.USD), 0.4)
        self.assertFalse(stack.reserve(Resource.USD, 0.5))

    def test_a_reservation_is_at_every_level_or_at_none(self):
        tenant, stack = self.stack()
        self.assertTrue(stack.reserve(Resource.USD, 0.75))
        self.assertTrue(all(b.held[Resource.USD] == 0.75 for b in stack.levels))
        self.assertFalse(stack.reserve(Resource.USD, 0.75))
        self.assertTrue(all(b.held[Resource.USD] == 0.75 for b in stack.levels))
        stack.settle(Resource.USD, 0.75, 0.25)
        self.assertAlmostEqual(tenant.spent[Resource.USD], 99.25)
        self.assertAlmostEqual(stack.remaining(Resource.USD), 0.75)
        self.assertIsNone(stack.breached())
        stack.settle(Resource.USD, 0.0, 0.75)
        self.assertEqual(stack.breached(), ("tenant", Resource.USD))

    def test_checking_before_each_call_overruns_and_reserving_does_not(self):
        """43.5: forty cents left, a tool call of thirty-five and a model
        turn of sixty. Every check passes and the run overruns by 137%."""
        costs = [0.35, 0.60]
        checked = Allowance("run", {Resource.USD: 0.40})
        for c in costs:
            if checked.remaining(Resource.USD) > 0:           # "is there anything left?"
                checked.spent[Resource.USD] = checked.spent.get(Resource.USD, 0.0) + c
        self.assertAlmostEqual(-checked.remaining(Resource.USD) / 0.40, 1.375)
        reserved = BudgetStack([Allowance("run", {Resource.USD: 0.40})])
        self.assertFalse(reserved.reserve(Resource.USD, sum(costs)))  # refused before a cent
        self.assertEqual(reserved.remaining(Resource.USD), 0.40)

    def test_concurrent_reservations_never_exceed_the_limit(self):
        stack = BudgetStack([Allowance("tenant", {Resource.TOKENS: 10_000})])
        got = []

        def take():
            for _ in range(200):
                got.append(stack.reserve(Resource.TOKENS, 7))
        threads = [threading.Thread(target=take) for _ in range(16)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sum(got), 10_000 // 7)
        self.assertGreaterEqual(stack.remaining(Resource.TOKENS), 0)


class Ladder(unittest.TestCase):
    def health(self, **kw):
        h = types.SimpleNamespace(effectful_tool_error_rate=0.0, primary_provider_down=False,
                                  fallback_provider_down=False, token_refusal_rate=0.0,
                                  p95_latency_ratio=1.0)
        h.__dict__.update(kw)
        return h

    def test_down_at_once_and_up_one_rung_per_two_healthy_intervals(self):
        c = DegradationController()
        self.assertIs(c.evaluate(self.health(effectful_tool_error_rate=0.5)), Mode.READ_ONLY)
        seen = [c.evaluate(self.health()) for _ in range(9)]
        self.assertEqual(seen, [Mode.READ_ONLY, Mode.SINGLE_PROVIDER, Mode.SINGLE_PROVIDER,
                                Mode.NARROW, Mode.NARROW, Mode.NO_SPECULATION,
                                Mode.NO_SPECULATION, Mode.FULL, Mode.FULL])

    def test_a_dependency_that_flaps_does_not_make_the_system_flap(self):
        c = DegradationController()
        modes = [c.evaluate(self.health(primary_provider_down=bool(i % 2 == 0)))
                 for i in range(40)]
        self.assertEqual(set(modes), {Mode.SINGLE_PROVIDER})

    def test_two_problems_give_the_lower_rung(self):
        c = DegradationController()
        self.assertIs(c.evaluate(self.health(token_refusal_rate=0.2, p95_latency_ratio=3.0)),
                      Mode.NARROW)
        self.assertIs(c.evaluate(self.health(token_refusal_rate=0.2,
                                             effectful_tool_error_rate=0.3)), Mode.READ_ONLY)

    def test_nothing_to_run_on_is_the_bottom_rung(self):
        c = DegradationController()
        self.assertIs(c.evaluate(self.health(primary_provider_down=True)), Mode.SINGLE_PROVIDER)
        self.assertIs(c.evaluate(self.health(primary_provider_down=True,
                                             fallback_provider_down=True)), Mode.REFUSE)

    def test_recovery_restarts_its_count_when_health_stops_improving(self):
        c = DegradationController(Mode.NARROW)
        c.evaluate(self.health())                                        # one healthy interval
        c.evaluate(self.health(token_refusal_rate=0.2))                  # and then not
        self.assertEqual((c.mode, c.healthy_intervals), (Mode.NARROW, 0))


class Ideas(unittest.TestCase):
    def history(self, *turns):
        msgs = [Message("system", "s"), Message("user", "task")]
        for i, (name, args, out) in enumerate(turns):
            msgs.append(Message("assistant", None, [ToolCall(f"c{i}", name, args)]))
            msgs.append(Message("tool", out, tool_call_id=f"c{i}"))
        return msgs

    def test_the_same_approach_three_times_is_a_loop_not_a_dead_end(self):
        h = self.history(*[("read_file", {"path": p}, "ERROR no such file") for p in "abc"])
        self.assertFalse(out_of_ideas(h))

    def test_three_different_approaches_is_a_dead_end(self):
        h = self.history(("read_file", {"path": "a"}, "ERROR no such file"),
                         ("search", {"pattern": "a"}, "ERROR index offline"),
                         ("list_dir", {"path": "."}, "ERROR permission denied"))
        self.assertTrue(out_of_ideas(h))

    def test_anything_that_worked_ends_the_streak(self):
        h = self.history(("read_file", {"path": "a"}, "ERROR no such file"),
                         ("search", {"pattern": "a"}, "3 matches"),
                         ("list_dir", {"path": "."}, "ERROR permission denied"),
                         ("fetch", {"url": "x"}, "ERROR 404"))
        self.assertFalse(out_of_ideas(h))
        self.assertTrue(out_of_ideas(h, k=2))

    def test_asking_is_a_priced_action(self):
        # A $40 task, 30% likely to work if the agent keeps going for another dollar.
        self.assertTrue(worth_asking(p_alone=0.30, value_usd=40.0, more_usd=1.0))
        # A 50-cent task is not worth a $2.50 interruption whatever the odds.
        self.assertFalse(worth_asking(p_alone=0.05, value_usd=0.50, more_usd=0.02))
        # And an agent that will very probably manage should be left to.
        self.assertFalse(worth_asking(p_alone=0.92, value_usd=40.0, more_usd=1.0))


class Waste(unittest.TestCase):
    def test_two_systems_with_one_failure_rate_and_a_tenfold_difference(self):
        ok, bad = RunStatus.COMPLETED, RunStatus.FAILED
        late = [(ok, 1.00)] * 90 + [(bad, 0.95)] * 10        # fails at step 38 of 40
        early = [(ok, 1.00)] * 90 + [(bad, 0.075)] * 10      # fails at step 3
        self.assertAlmostEqual(wasted_spend(late), 0.0955, places=3)
        self.assertAlmostEqual(wasted_spend(early), 0.0083, places=3)
        self.assertGreater(wasted_spend(late) / wasted_spend(early), 10)

    def test_a_run_that_is_parked_has_wasted_nothing_yet(self):
        runs = [(RunStatus.COMPLETED, 1.0), (RunStatus.SUSPENDED, 5.0), (RunStatus.CANCELLED, 1.0)]
        self.assertEqual(wasted_spend(runs), 0.5)
        self.assertEqual(wasted_spend([]), 0.0)


# ---------------------------------------------------------------------------
class UntilIdle:
    """A shutdown flag that sets itself the first time the worker finds
    nothing to claim: worker_loop, run in the test's own thread."""

    def __init__(self):
        self.done = False

    def is_set(self):
        return self.done

    def wait(self, s):
        self.done = True

    def set(self):
        self.done = True


NAMES = frozenset({"lookup_order", "create_refund", "add_note", "send_email", "purge_cache",
                   "ask_human"})


class Desk(Virtual):
    """The support desk of Chapter 39, with a far side that fails on
    request and the reliability layer around it."""

    def setUp(self):
        super().setUp()
        model.clear_routes()
        self.store = SqliteStateStore()
        self.world, self.faults, self.slept = World(), Faults(), []
        self.transports = []

    def sleep(self, s):
        self.slept.append(s)
        self.clock.advance(s)

    def rel(self, **kw):
        health = kw.pop("health", None) or HealthView(threshold=kw.pop("threshold", 5),
                                                      cooldown_s=60.0)
        return Reliability(health=health, sleep=self.sleep, rng=random.Random(3), **kw)

    def plane(self, rel, *, ask=False):
        inner = make_tools(self.world)
        return GuardedPlane(flaky(with_ask_human(inner) if ask else inner, self.faults), rel)

    def cap(self):
        return Capability(run_id="r", principal="support", tools=NAMES, resources=frozenset(),
                          limits={}, expires_at=1e12)

    def gateway(self, policy, name="model"):
        prefix = f"fake-{id(self)}-{len(self.transports)}"
        self.transports.append(fakes.PolicyTransport(policy))
        fakes.use(self.transports[-1], prefix=prefix)
        return FlakyGateway(Gateway(prefix), self.faults, name)

    def deps(self, policy, rel, *, ask=False, fallback=None, cfg=None):
        inner = make_tools(self.world)
        plane = flaky(with_ask_human(inner) if ask else inner, self.faults)
        base = durable.Deps(store=self.store, tools=plane, gateway=self.gateway(policy),
                            policy=SimplePolicy(plane, on_decision=self.store.fire),
                            cfg=cfg or durable.Config())
        return reliable(base, rel, fallback=fallback)

    def create(self, *ids):
        for rid in ids or ("r",):
            self.store.create(RunState.new(rid, goal=GOAL, principal="support"))

    def drain(self, deps):
        wd = WorkerDeps(store=self.store, agent=deps,
                        scheduler=Scheduler(self.store, SchedConfig(50)),
                        tenants=Tenants(self.store, pool_size=4), shutdown=UntilIdle())
        worker_loop(WorkerConfig("w1", lease_s=600.0), wd)
        return wd

    def once(self):
        """What a clean run leaves on the far side."""
        return (len(self.world.refunds), len(self.world.emails), len(self.world.notes))


class OneLayer(Desk):
    """43.3.1 and 24.2.1: the tool plane is the layer that retries, because
    it is the layer that knows whether a second attempt is safe."""

    def call(self, plane, name, key=None, **args):
        return plane.execute(ToolCall("c1", name, args), self.cap(), idempotency_key=key)

    def test_a_read_that_fails_twice_is_a_read_that_worked(self):
        rel = self.rel()
        self.faults.plan["lookup_order"] = ["fail", "fail"]
        out = self.call(self.plane(rel), "lookup_order", order_id="ord_1001")
        self.assertIn("dana@example.com", out)              # the model sees no failure (24.6)
        self.assertEqual(self.faults.calls["lookup_order"], 3)
        self.assertTrue(0 <= self.slept[0] <= 0.25 and 0 <= self.slept[1] <= 0.5)

    def test_when_the_attempts_run_out_the_model_is_told_how_many(self):
        rel = self.rel()
        self.faults.down.add("lookup_order")
        out = self.call(self.plane(rel), "lookup_order", order_id="ord_1001")
        self.assertTrue(out.startswith("ERROR lookup_order failed"))
        self.assertIn("connection reset; tried 3 time(s)", out)

    def test_with_the_budget_spent_a_failing_call_is_tried_once(self):
        rel = self.rel(threshold=10_000, retries=RetryBudget(floor=2))
        self.faults.down.add("lookup_order")
        plane = self.plane(rel)
        outs = [self.call(plane, "lookup_order", order_id="ord_1001") for _ in range(5)]
        self.assertEqual(self.faults.calls["lookup_order"], 3 + 4)       # not 15
        self.assertIn("tried 1 time(s)", outs[-1])

    def test_an_idempotent_write_is_retried_under_the_same_key(self):
        rel = self.rel()
        self.faults.plan["create_refund"] = ["lost"]        # it happened; the reply was lost
        out = self.call(self.plane(rel), "create_refund", key="k1",
                        order_id="ord_1001", amount_cents=4200)
        self.assertIn("refund created", out)
        self.assertEqual(self.faults.calls["create_refund"], 2)
        self.assertEqual(list(self.world.refunds), ["k1"])  # once, on the far side

    def test_a_write_whose_outcome_is_unknown_is_not_answered_at_all(self):
        """Not repeated, and not reported as failed either: the plane
        raises, and the step that would have recorded an answer does not
        commit (the run-level half of this is the class below)."""
        rel = self.rel()
        plane = self.plane(rel)
        self.faults.plan["send_email"] = ["lost"]
        with self.assertRaises(Ambiguous):
            self.call(plane, "send_email", key="k2", to="dana@example.com", subject="Your refund")
        self.assertEqual((self.faults.calls["send_email"], len(self.world.emails)), (1, 1))
        # An idempotent write is retried first, and is just as unknown when that runs out.
        self.faults.plan["create_refund"] = ["lost", "fail", "fail"]
        with self.assertRaises(Ambiguous):
            self.call(plane, "create_refund", key="k5", order_id="ord_1001", amount_cents=4200)
        self.assertEqual((self.faults.calls["create_refund"], len(self.world.refunds)), (3, 1))
        # A read that runs out of attempts is simply a failure. Nothing happened.
        self.faults.down.add("lookup_order")
        self.assertTrue(self.call(plane, "lookup_order", order_id="ord_1001")
                        .startswith("ERROR lookup_order failed"))

    def test_a_permanent_error_is_the_tool_working(self):
        rel = self.rel()
        out = self.call(self.plane(rel), "lookup_order", order_id="ord_404")
        self.assertTrue(out.startswith("ERROR: KeyError"))
        self.assertEqual(self.faults.calls["lookup_order"], 1)
        self.assertEqual(rel.health.breaker("lookup_order").failures, 0)

    def test_an_open_breaker_is_a_tool_that_is_not_in_the_list(self):
        rel = self.rel()
        plane = self.plane(rel)
        self.faults.down.add("lookup_order")
        for _ in range(2):                                   # three failures, then two
            self.call(plane, "lookup_order", order_id="ord_1001")
        self.assertIs(rel.health.breaker("lookup_order").state, BreakerState.OPEN)
        self.assertEqual(self.faults.calls["lookup_order"], 5)
        names = [d["name"] for d in plane.definitions(self.cap())]
        self.assertNotIn("lookup_order", names)
        self.assertIn("create_refund", names)
        self.assertEqual(unavailable_note(plane.registry, rel.health, self.cap().tools),
                         "`lookup_order` is temporarily unavailable.")
        # A call that was already on its way is refused without touching the far side.
        out = self.call(plane, "lookup_order", order_id="ord_1001")
        self.assertTrue(out.startswith("ERROR lookup_order is temporarily unavailable"))
        self.assertEqual(self.faults.calls["lookup_order"], 5)
        # After the cooldown it is listed again, and the next call is the probe.
        self.faults.down.clear()
        self.clock.advance(60)
        self.assertIn("lookup_order", [d["name"] for d in plane.definitions(self.cap())])
        self.assertIn("dana@example.com", self.call(plane, "lookup_order", order_id="ord_1001"))
        self.assertIs(rel.health.breaker("lookup_order").state, BreakerState.CLOSED)


class Unknowns(Desk):
    """43.3.1: an effect whose outcome nobody knows is handled as an
    interrupted one. The run is put down with the intent in its ledger, and
    Chapter 39's reconciliation settles it when the run is picked up."""

    def go(self, purge=False, rounds=8):
        rel = self.rel()
        policy = from_transcript(lambda m: refund_agent(m, purge=purge))
        deps = self.deps(policy, rel)
        self.create()
        for _ in range(rounds):
            self.drain(deps)
            self.clock.advance(5)
        return deps

    def ledger(self):
        return {(e.tool, e.status) for e in self.store.effects("r")}

    def test_a_lost_response_is_found_by_asking_the_far_side(self):
        self.faults.plan["send_email"] = ["lost"]
        self.go()
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(self.once(), (1, 1, 1))                 # one email, not two
        self.assertEqual(self.faults.calls["send_email"], 1)     # and it was never re-sent
        self.assertIn(("send_email", "ok"), self.ledger())
        self.assertIn("yielded", [e.kind for e in self.store.events("r")])

    def test_a_request_that_never_arrived_is_sent_again_under_its_key(self):
        self.faults.plan["send_email"] = ["fail"]
        self.go()
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)
        self.assertEqual((self.once(), self.faults.calls["send_email"]), ((1, 1, 1), 2))
        self.assertEqual(len({e["ref"] for e in self.world.emails}), 1)

    def test_a_refund_that_landed_and_then_failed_three_times_is_one_refund(self):
        """The case that used to be two: told the refund had failed, a model
        asks again, under a new call and so a new key."""
        self.faults.plan["create_refund"] = ["lost", "fail", "fail"]
        self.go()
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)
        self.assertEqual(self.once(), (1, 1, 1))
        told = json.dumps(self.transports[-1].requests[-1]["messages"])
        self.assertNotIn("create_refund failed", told)           # it was never told that

    def test_a_note_that_never_landed_is_retried_under_its_key(self):
        self.faults.plan["add_note"] = ["fail", "fail", "fail"]
        self.go()
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)
        self.assertEqual((self.once(), self.faults.calls["add_note"]), ((1, 1, 1), 4))

    def test_what_nothing_can_settle_waits_for_a_person(self):
        self.faults.plan["purge_cache"] = ["lost"]
        deps = self.go(purge=True)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertEqual(state.resume.reason,
                         "unresolved effect: purge_cache at step 3 may or may not have completed")
        self.assertEqual(len(self.world.purges), 1)              # it had happened
        [intent] = [e for e in self.store.effects("r") if e.status == "intent"]
        self.store.settle_effect("r", intent.idempotency_key, "ok")
        self.store.release("r")
        self.drain(deps)
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)
        self.assertEqual((self.once(), len(self.world.purges)), ((1, 1, 1), 1))

    def test_a_far_side_that_stays_down_is_waited_for_and_never_reported_as_failed(self):
        """Five failures open the breaker. A fresh call would now be told
        the tool is unavailable. This one is not fresh: three requests went
        out under its key and none was answered, so the run waits, and
        when the tool comes back the note lands once."""
        self.faults.down.add("add_note")
        deps = self.go(rounds=12)
        state = load(self.store, "r")
        self.assertEqual((state.status, state.step), (RunStatus.SUSPENDED, 3))
        self.assertEqual(self.faults.calls["add_note"], 5)   # then the breaker opened
        self.assertNotIn(("add_note", "failed"), self.ledger())
        self.faults.down.clear()
        self.clock.advance(61)
        for _ in range(4):
            self.drain(deps)
            self.clock.advance(5)
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)
        self.assertEqual(self.once(), (1, 1, 1))

    def test_a_call_that_was_never_sent_is_a_definite_failure(self):
        """The breaker is already open when the model asks. Nothing went
        out, so nothing is unknown, and the model is told."""
        rel = self.rel()
        for _ in range(5):
            rel.health.breaker("add_note").record(False)
        deps = self.deps(REFUND.__func__, rel)
        self.create()
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual((self.faults.calls["add_note"], len(self.world.notes)), (0, 0))
        self.assertIn(("add_note", "failed"), self.ledger())


class Bulkhead(unittest.TestCase):
    def test_a_cap_on_every_tool_that_can_hold_a_slot_for_long(self):
        reg = ToolRegistry([])
        plane = ToolPlane(reg, deadlines={"run_query": 60.0, "lookup": 2.0, "export": 10.0})
        self.assertEqual(default_caps(plane.deadlines), {"run_query": 8})

    def test_a_slow_tool_cannot_take_every_slot(self):
        gate, entered = threading.Event(), threading.Semaphore(0)

        def run_query(sql: str) -> str:
            entered.release()
            gate.wait(5)
            return "rows"

        reg = ToolRegistry([Tool("run_query", "q", {}, run_query),
                            Tool("lookup", "l", {}, lambda key: "found")])
        inner = ToolPlane(reg, effects={"run_query": Effect(Effect.READ),
                                        "lookup": Effect(Effect.READ)},
                          deadlines={"run_query": 60.0})
        rel = Reliability(bulkheads=Bulkheads(default_caps(inner.deadlines)))
        plane = GuardedPlane(inner, rel)
        cap = Capability("r", "p", frozenset({"run_query", "lookup"}), frozenset(), {}, 1e12)
        outs = []
        threads = [threading.Thread(target=lambda i=i: outs.append(
            plane.execute(ToolCall(f"c{i}", "run_query", {"sql": "select 1"}), cap)))
            for i in range(8)]
        [t.start() for t in threads]
        for _ in range(8):
            self.assertTrue(entered.acquire(timeout=5))      # eight are inside
        t0 = time.monotonic()
        ninth = plane.execute(ToolCall("c9", "run_query", {"sql": "select 1"}), cap)
        self.assertTrue(ninth.startswith("ERROR run_query is at its concurrency limit"))
        self.assertLess(time.monotonic() - t0, 0.5)          # told at once; it did not queue
        self.assertEqual(plane.execute(ToolCall("c10", "lookup", {"key": "k"}), cap), "found")
        gate.set()
        [t.join() for t in threads]
        self.assertEqual(outs, ["rows"] * 8)
        self.assertEqual(rel.bulkheads.in_use["run_query"], 0)
        self.assertEqual(rel.bulkheads.refused, {"run_query": 1})


class Hedging(unittest.TestCase):
    def ctx(self, delays, budget=None):
        calls, lock = [], threading.Lock()

        def execute(call, cap):
            with lock:
                i = len(calls)
                calls.append(time.monotonic())
            time.sleep(delays[i])
            return f"result {i}"
        tools = types.SimpleNamespace(
            execute=execute,
            effect_class=lambda name: Effect.READ if name == "search" else Effect.DESTRUCTIVE)
        return types.SimpleNamespace(tools=tools, capability=None,
                                     retry_budget=budget or RetryBudget()), calls

    def test_a_call_inside_its_p95_is_sent_once(self):
        ctx, calls = self.ctx([0.01])
        out = asyncio.run(hedged(ToolCall("c", "search", {}), ctx, p95_s=0.2))
        self.assertEqual((out, len(calls)), ("result 0", 1))

    def test_a_slow_one_is_sent_again_and_the_first_answer_wins(self):
        ctx, calls = self.ctx([0.6, 0.01])

        async def timed():
            t0 = time.monotonic()           # (asyncio.run itself waits for the slow thread)
            return await hedged(ToolCall("c", "search", {}), ctx, p95_s=0.05), \
                time.monotonic() - t0
        out, took = asyncio.run(timed())
        self.assertEqual((out, len(calls)), ("result 1", 2))
        self.assertLess(took, 0.4)

    def test_a_hedge_spends_the_retry_budget_and_goes_without_when_there_is_none(self):
        spent = RetryBudget(floor=0)
        ctx, calls = self.ctx([0.15, 0.01], budget=spent)
        out = asyncio.run(hedged(ToolCall("c", "search", {}), ctx, p95_s=0.02))
        self.assertEqual((out, len(calls)), ("result 0", 1))

    def test_an_effectful_call_is_never_hedged(self):
        ctx, calls = self.ctx([0.01])
        with self.assertRaises(NotHedgeable):
            asyncio.run(hedged(ToolCall("c", "send_email", {}), ctx, p95_s=0.05))
        self.assertEqual(calls, [])


# ---------------------------------------------------------------------------
REFUND = staticmethod(from_transcript(refund_agent))


class Providers(Desk):
    """43.3 on the model side: a provider that is failing is waited for."""
    policy = REFUND

    def model_calls(self):
        return self.faults.calls["model"]

    def test_a_clean_run_is_unchanged_by_the_layer_around_it(self):
        rel = self.rel()
        self.create()
        self.drain(self.deps(self.policy, rel))
        state = load(self.store, "r")
        self.assertEqual((state.status, state.step), (RunStatus.COMPLETED, 4))
        self.assertEqual(self.once(), (1, 1, 1))
        self.assertIsNone(rel.degraded("r"))

    def test_an_outage_costs_five_requests_and_then_one_per_cooldown(self):
        rel = self.rel()
        deps = self.deps(self.policy, rel)
        self.create(*[f"r{i}" for i in range(6)])
        self.faults.down.add("model")
        for _ in range(40):                                  # ten minutes of outage
            self.drain(deps)
            self.clock.advance(15)
        # Six runs, each wanting a model turn every time it wakes, for ten
        # minutes: five failures opened the breaker, and after that one
        # probe per cooldown is all the provider was sent.
        self.assertEqual(self.model_calls(), 12)
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) FROM runs WHERE status='suspended'").fetchone()[0], 6)
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) FROM runs WHERE status='running'").fetchone()[0], 0)    # no worker held
        self.assertEqual(dead_letters(self.store), [])
        self.faults.down.clear()
        for _ in range(12):
            self.clock.advance(61)
            self.drain(deps)
        states = [load(self.store, f"r{i}") for i in range(6)]
        self.assertEqual({s.status for s in states}, {RunStatus.COMPLETED})
        self.assertEqual({s.step for s in states}, {4})      # an outage is not a step
        self.assertEqual(self.once(), (6, 6, 6))

    def test_a_429_passes_through_and_is_nobodys_failure(self):
        rel = self.rel()
        deps = self.deps(self.policy, rel)
        self.create()
        self.faults.plan["model"] = ["429"]
        self.drain(deps)
        self.assertIs(load(self.store, "r").machine, S.BACKING_OFF)
        self.assertEqual(rel.health.breaker(PRIMARY).failures, 0)
        self.clock.advance(2.1)
        self.drain(deps)
        self.assertEqual(load(self.store, "r").status, RunStatus.COMPLETED)

    def test_what_an_http_client_raises_is_sorted_the_same_way(self):
        import urllib.error
        from reliability import ReliableGateway, transient
        http = lambda code, headers=None: urllib.error.HTTPError("u", code, "x", headers or {}, None)
        self.assertTrue(transient(http(503)) and transient(TimeoutError())
                        and transient(ConnectionResetError()) and transient(urllib.error.URLError("dns")))
        self.assertFalse(transient(http(400)) or transient(ValueError("bad schema")))
        rel = self.rel()

        class Raises:
            def __init__(self, exc): self.exc = exc
            def complete(self, req, cap): raise self.exc
        req = durable.Request([Message("system", "s")], [])
        with self.assertRaises(RateLimited) as limited:          # a 429, with its header
            ReliableGateway(Raises(http(429, {"Retry-After": "7"})), rel).complete(req, self.cap())
        self.assertEqual(limited.exception.retry_after, 7.0)
        self.assertEqual(rel.health.breaker(PRIMARY).failures, 0)
        with self.assertRaises(urllib.error.HTTPError):          # a 400 is ours to fix
            ReliableGateway(Raises(http(400)), rel).complete(req, self.cap())
        self.assertEqual(rel.health.breaker(PRIMARY).failures, 0)
        with self.assertRaises(RateLimited):                     # a 503 is waited for
            ReliableGateway(Raises(http(503)), rel).complete(req, self.cap())
        self.assertEqual(rel.health.breaker(PRIMARY).failures, 1)

    def test_with_a_fallback_the_run_does_not_wait(self):
        rel = self.rel()
        fallback = self.gateway(self.policy, name="fallback")
        deps = self.deps(self.policy, rel, fallback=fallback)
        self.create("r0", "r1")
        self.faults.down.add("model")
        self.drain(deps)
        self.assertEqual({load(self.store, r).status for r in ("r0", "r1")},
                         {RunStatus.COMPLETED})
        self.assertEqual(self.model_calls(), 5)              # then the breaker opened
        self.assertEqual(self.faults.calls["fallback"], 8)
        self.assertIs(rel.controller.evaluate(rel.health), Mode.SINGLE_PROVIDER)
        self.assertEqual(self.once(), (2, 2, 2))

    def test_with_nothing_to_run_on_admission_closes(self):
        from queues import AdmissionConfig, AdmissionDeps, Class, RunRequest
        rel = self.rel()
        for _ in range(5):
            rel.health.note_model(PRIMARY, False)
        rel.tick()
        self.assertIs(rel.mode, Mode.REFUSE)
        adm = AdmissionDeps(self.store, Tenants(self.store, pool_size=4), AdmissionConfig())
        req = RunRequest(tenant="acme", goal="g", interactive=True)
        refused = admit_reliably(req, SystemHealth(self.store), adm, rel)
        self.assertFalse(refused.accepted)
        self.assertEqual((refused.reason, refused.retry_after), ("dependencies unavailable", 60.0))
        rel.controller.mode = Mode.FULL
        self.assertTrue(admit_reliably(req, SystemHealth(self.store), adm, rel).accepted)


class ReadOnly(Desk):
    """43.7: the rung that justifies the ladder."""

    def test_an_agent_that_may_not_act_can_still_answer(self):
        rel = self.rel(controller=DegradationController(Mode.READ_ONLY), interval_s=1e12)
        rel.evaluated_at = self.clock()
        deps = self.deps(careful, rel)
        self.create()
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertIn("this run is read-only", state.answer)
        self.assertEqual(self.world.applied, [])             # it touched nothing
        sent = self.transports[-1].requests[-1]
        self.assertEqual([d["function"]["name"] for d in sent["tools"]], ["lookup_order"])
        self.assertIn("This run is read-only", sent["messages"][0]["content"])
        self.assertIs(rel.degraded("r"), Mode.READ_ONLY)     # and the response can say so

    def test_effectful_tools_failing_is_what_sends_the_system_there(self):
        rel = self.rel(threshold=10_000)
        plane = self.plane(rel)
        self.faults.down.update({"send_email", "create_refund"})
        for i in range(12):
            with self.assertRaises(Ambiguous):
                plane.execute(ToolCall(f"c{i}", "send_email", {"to": "a", "subject": "b"}),
                              self.cap(), idempotency_key=f"k{i}")
        self.assertGreater(rel.health.effectful_tool_error_rate, 0.20)
        self.assertIs(rel.tick(), Mode.READ_ONLY)


class Asking(Desk):
    """43.8: escalation, with a deadline and a default."""

    def setUp(self):
        super().setUp()
        self.timers = Timers(self.store)
        self.desk = Escalations(self.store, self.timers, deadline_s=4 * 3600.0)

    def stuck(self):
        rel = self.rel(escalations=self.desk)
        deps = self.deps(wall_hitter, rel)
        self.faults.refusing.update({"create_refund", "send_email", "purge_cache"})
        self.create()
        self.drain(deps)
        return rel, deps

    def test_three_different_failures_park_the_run_for_a_person(self):
        self.stuck()
        state = load(self.store, "r")
        self.assertEqual((state.status, state.step), (RunStatus.SUSPENDED, 3))   # no fourth try
        self.assertEqual(state.resume.reason, "three different approaches have failed")
        self.assertIsNone(self.store.row("r")["resume_at"])  # nobody will claim it: it waits
        self.assertEqual(self.store.db.execute(
            "SELECT kind, fire_at FROM timers WHERE run_id='r'").fetchall(),
            [("deadline", self.clock() + 4 * 3600.0)])

    def test_an_answer_reaches_the_model_and_the_run_goes_on(self):
        rel, deps = self.stuck()
        self.assertTrue(self.desk.answer("r", "Leave a note that we will call the customer."))
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(state.answer, "Left a note on the order, as instructed.")
        self.assertEqual(len(self.world.notes), 1)
        self.assertIn("A person has answered your request for help",
                      self.transports[-1].requests[-1]["messages"][-1]["content"])
        # The deadline that was armed for the wait fires later and finds a run that moved on.
        self.clock.advance(5 * 3600)
        self.timers.sweep()
        self.assertIsNone(self.store.cancel_requested("r"))

    def test_nobody_answers_and_the_run_is_stopped_with_its_work_on_record(self):
        rel, deps = self.stuck()
        self.clock.advance(4 * 3600 + 1)
        self.assertEqual(len(self.timers.sweep()), 1)
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.CANCELLED)
        self.assertEqual(state.note,
                         "nobody answered in time: three different approaches have failed")
        self.assertEqual(state.step, 3)

    def test_the_model_can_ask_and_the_reply_is_the_tools_result(self):
        rel = self.rel(escalations=self.desk)
        deps = self.deps(asker, rel, ask=True)
        self.create()
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual((state.status, state.machine),
                         (RunStatus.SUSPENDED, S.AWAITING_APPROVAL))
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) FROM timers WHERE run_id='r' AND kind='deadline'").fetchone()[0], 1)
        self.assertTrue(self.desk.answer("r", "Refund half; the item was used.", deps.policy))
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual([r["amount_cents"] for r in self.world.refunds.values()], [2100])

    def test_a_question_nobody_answers_ends_the_same_way(self):
        rel = self.rel(escalations=self.desk)
        deps = self.deps(asker, rel, ask=True)
        self.create()
        self.drain(deps)
        self.clock.advance(4 * 3600 + 1)
        self.timers.sweep()
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.CANCELLED)
        self.assertEqual(self.world.refunds, {})             # abandoned safely: nothing done


class Allowances(Desk):
    """43.5 on a durable run: a breach suspends, and a grant resumes."""

    def test_a_run_out_of_allowance_is_parked_and_a_grant_finishes_it(self):
        budgets = Budgets(self.store, {Resource.TOKENS: 250.0}, max_output_tokens=20)
        rel = self.rel(budgets=budgets)
        deps = self.deps(REFUND.__func__, rel)
        self.create()
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.SUSPENDED)  # not FAILED
        self.assertEqual(state.resume.reason, "needs_budget: tokens")
        self.assertGreater(state.step, 0)
        spent = state.budget_spent.input_tokens + state.budget_spent.output_tokens
        self.assertLessEqual(spent, 250)                     # stopped BEFORE the overrun
        done_before = self.once()
        budgets.grant("r", Resource.TOKENS, 10_000.0, by="finance-lead")
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertIsNone(state.resume)
        self.assertEqual(self.once(), (1, 1, 1))             # nothing redone
        self.assertEqual(self.store.db.execute(
            "SELECT kind, amount, granted_by FROM budget_grants").fetchall(),
            [("tokens", 10_000.0, "finance-lead")])
        self.assertLessEqual(done_before, (1, 1, 1))

    def test_a_tenants_allowance_is_shared_by_its_runs(self):
        tenant = Allowance("tenant", {Resource.STEPS: 6.0})
        budgets = Budgets(self.store, {Resource.STEPS: 40.0}, parents=[tenant])
        rel = self.rel(budgets=budgets)
        deps = self.deps(REFUND.__func__, rel)
        self.create("r0", "r1")
        self.drain(deps)
        states = [load(self.store, r) for r in ("r0", "r1")]
        self.assertEqual(sorted(s.status.value for s in states), ["completed", "suspended"])
        self.assertEqual(sum(s.step for s in states), 6)     # four, and then two of four
        self.assertEqual(tenant.spent[Resource.STEPS], 6.0)
        self.assertEqual(tenant.held[Resource.STEPS], 0.0)   # every reservation settled


class Repair(Desk):
    """43.6: invariants on every state, and repair from the log."""

    def partway(self, policy=REFUND.__func__, transitions=6, every=2, rel=None):
        """Run the refund until `transitions` have committed, then put the
        run back as a stopping worker would."""
        rel = rel or self.rel()
        deps = self.deps(policy, rel, cfg=durable.Config(snapshot_every=every))
        self.create()
        durable.work(deps, "w0", "r", max_transitions=transitions)
        self.store.release_lease("r", "w0")
        return rel, deps

    def kinds(self):
        return [r[0] for r in self.store.db.execute(
            "SELECT kind FROM run_events WHERE run_id='r' ORDER BY seq")]

    def test_every_state_the_runtime_produces_passes(self):
        rel, deps = self.partway(transitions=100)
        events, unreadable = readable_events(self.store, "r")
        self.assertEqual(unreadable, [])
        ledger = self.store.effects("r")
        for cutoff in range(1, len(events) + 1):
            state = fold("r", events[:cutoff])
            state.effects = [e for e in ledger if e.step <= state.step]
            self.assertEqual(check_invariants(state), [], (cutoff, events[cutoff - 1].kind))
        self.assertTrue(audit(self.store, "r"))

    def test_each_violation_is_seen(self):
        self.partway(transitions=100)
        good = load(self.store, "r")
        self.assertEqual(check_invariants(good), [])
        from dataclasses import replace as change
        from durable import EffectRecord, Resume, Spend
        intent = EffectRecord("r", 1, "send_email", "fp", "k", "destructive", 0.0)
        cases = [
            (change(good, step=-1), Violation.IMPOSSIBLE_COUNTERS),
            (change(good, snapshot_seq=good.seq + 1), Violation.IMPOSSIBLE_COUNTERS),
            (change(good, resume=Resume.human("x")), Violation.TERMINAL_WITH_RESUME),
            (change(good, status=RunStatus.RUNNING), Violation.STATUS_DISAGREES),
            (change(good, machine=S.AWAITING_MODEL), Violation.STATUS_DISAGREES),
            (change(good, budget_spent=Spend(-5, 0)), Violation.SPEND_IMPLAUSIBLE),
            (change(good, effects=good.effects + [intent]), Violation.STRANDED_INTENT),
            (change(good, effects=[change(good.effects[0], step=99)]), Violation.LEDGER_AHEAD),
        ]
        for state, expected in cases:
            self.assertIn(expected, check_invariants(state), expected)
        over = change(good, budget_spent=Spend(input_tokens=1_000, output_tokens=0))
        self.assertEqual(check_invariants(over, max_input_tokens=800), [])       # over, plausibly
        self.assertEqual(check_invariants(over, max_input_tokens=500),
                         [Violation.SPEND_IMPLAUSIBLE])                          # 2x: not a run

    def test_a_plan_that_cannot_be_executed_is_a_violation(self):
        from taskgraph import Artifact, Node, TaskGraph
        self.partway(transitions=100)
        good = load(self.store, "r")
        root = Node("root", None, "compound", "do it")
        leaf = lambda nid, **kw: Node(nid, "root", "primitive", nid, tool="lookup_order", **kw)
        good.plan = TaskGraph({"root": root, "a": leaf("a", depends_on=["b"]),
                               "b": leaf("b", depends_on=["a"])}, "root")
        self.assertIn(Violation.PLAN_STRUCTURE, check_invariants(good))
        good.plan = TaskGraph({"root": root, "a": leaf("a", consumes=["report"])}, "root")
        self.assertIn(Violation.DANGLING_ARTIFACT, check_invariants(good))
        good.plan = TaskGraph({"root": root, "a": leaf("a", produces=[Artifact("report", "text")]),
                               "b": leaf("b", consumes=["report"], depends_on=["a"])}, "root")
        self.assertEqual(check_invariants(good), [])

    def test_a_truncated_snapshot_costs_nothing_but_a_replay(self):
        rel, deps = self.partway()
        self.assertGreater(self.store.db.execute(
            "SELECT COUNT(*) FROM run_snapshots").fetchone()[0], 0)
        self.store.db.execute("UPDATE run_snapshots SET state = substr(state, 1, 60)")
        with self.assertRaises(json.JSONDecodeError):
            load(self.store, "r")                            # what the next worker meets
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(self.once(), (1, 1, 1))             # nothing done twice
        self.assertEqual(dead_letters(self.store), [])
        self.assertIn("recovered", self.kinds())
        self.assertEqual(read_only_runs(self.store), set())  # the log was whole
        self.assertEqual(self.store.row("r")["seq"], state.seq)

    def test_a_snapshot_that_is_wrong_and_plausible_needs_the_audit(self):
        rel, deps = self.partway()
        seq, raw = self.store.db.execute(
            "SELECT seq, state FROM run_snapshots ORDER BY seq DESC LIMIT 1").fetchone()
        doc = json.loads(raw)
        doc["repeats"] = 2                                   # one repeat from failing as a loop
        self.store.db.execute("UPDATE run_snapshots SET state=? WHERE seq=?",
                              (json.dumps(doc), seq))
        loaded = load(self.store, "r")
        self.assertEqual(loaded.repeats, 2)
        self.assertEqual(check_invariants(loaded), [])       # every invariant passes
        self.assertFalse(audit(self.store, "r"))             # and the log disagrees
        recover("r", self.store)
        self.assertEqual(load(self.store, "r").repeats, 0)
        self.assertTrue(audit(self.store, "r"))

    def test_a_bad_tail_is_set_aside_and_the_run_goes_on_read_only(self):
        rel, deps = self.partway(policy=careful, transitions=7)
        before = load(self.store, "r")
        self.assertEqual((before.step, self.once()), (3, (1, 1, 1)))     # the email has gone
        # The completion that began step 3 becomes unreadable. Everything after it
        # in the log now describes a step the state cannot reach.
        bad = self.store.db.execute(
            "SELECT MAX(seq) FROM run_events WHERE run_id='r' AND kind='completion'").fetchone()[0]
        self.store.db.execute("UPDATE run_events SET payload='{oops' WHERE run_id='r' AND seq=?",
                              (bad,))
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertIn("this run is read-only", state.answer)
        self.assertEqual(self.once(), (1, 1, 1))             # and it was not sent again
        self.assertEqual(read_only_runs(self.store), {"r"})
        kept, n, uri = self.store.db.execute(
            "SELECT kept_seq, events, held_uri FROM quarantine").fetchone()
        self.assertEqual(kept, bad - 1)
        held = json.loads(self.store.blobs.get(uri.split(":", 1)[1]))
        self.assertEqual(len(held["unreadable"]), n)
        self.assertEqual(sorted(e[3] for e in held["effects"]), ["add_note", "send_email"])
        self.assertEqual(dead_letters(self.store), [])
        lift_quarantine(self.store, "r")
        self.assertEqual(read_only_runs(self.store), set())

    def test_an_event_that_decodes_and_is_impossible_is_caught_at_the_step_boundary(self):
        rel, deps = self.partway(policy=careful, transitions=4)
        seq, payload = self.store.db.execute(
            "SELECT seq, payload FROM run_events WHERE run_id='r' AND kind='completion' "
            "ORDER BY seq DESC LIMIT 1").fetchone()
        doc = json.loads(payload)
        doc["set"]["step"] = -7
        self.store.db.execute("UPDATE run_events SET payload=? WHERE run_id='r' AND seq=?",
                              (json.dumps(doc), seq))
        self.store.drop_snapshots("r")
        self.assertIn(Violation.IMPOSSIBLE_COUNTERS, check_invariants(load(self.store, "r")))
        self.drain(deps)
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(check_invariants(state), [])
        self.assertEqual(read_only_runs(self.store), {"r"})

    def test_a_log_with_no_healthy_prefix_is_a_dead_letter(self):
        rel, deps = self.partway()
        self.store.db.execute("UPDATE run_events SET payload='{not json' "
                              "WHERE run_id='r' AND seq=1")
        self.store.drop_snapshots("r")
        with self.assertRaises(Unrecoverable):
            recover("r", self.store)
        self.drain(deps)
        [letter] = dead_letters(self.store)
        self.assertEqual((letter.run_id, letter.reason), ("r", DLQReason.UNPARSEABLE))

    def test_recovering_twice_without_progress_is_giving_up(self):
        """A failure that is not in the state at all: recovery "succeeds",
        the run fails the same way, and the second time it is a dead
        letter and not a loop."""
        rel, deps = self.partway()

        def broken_mint(*a, **kw):
            raise KeyError("policy bundle v7")
        deps.policy.mint = broken_mint
        self.drain(deps)                                     # terminates
        [letter] = dead_letters(self.store)
        self.assertEqual(letter.reason, DLQReason.UNPARSEABLE)
        self.assertIn("recovered once already", letter.detail)
        self.assertEqual(self.kinds().count("recovered"), 1)


class Around(unittest.TestCase):
    """43.10: the layer wraps what Chapters 39 to 42 built and disturbs none
    of it."""

    def task(self):
        class Wrapped(Task):
            def deps(task, store):
                rel = Reliability(
                    budgets=Budgets(store, {Resource.TOKENS: 1e9, Resource.STEPS: 100.0}),
                    escalations=Escalations(store, Timers(store)))
                return reliable(Task.deps(task, store), rel)
        return Wrapped(goal=GOAL, policy=from_transcript(refund_agent), make_world=World,
                       make_tools=make_tools)

    def test_chapter_39s_crash_suite_passes_with_every_wrapper_in_place(self):
        """Kill at every durable boundary of every step, resume under a
        second worker, and the far side has seen exactly what a clean run
        shows it. The kernel checks the invariants before every transition
        on the way, and none fails."""
        from crashtest import test_resumption_at_every_boundary as at_every_boundary
        model.clear_routes()
        at_every_boundary(self.task(), SqliteStateStore)

    def test_and_so_does_crashing_twice(self):
        from crashtest import count_boundaries, effect_multiset, run_to_completion, \
            run_with_crashes
        model.clear_routes()
        task = self.task()
        clean = run_to_completion(task, SqliteStateStore())
        n = len(count_boundaries(task, SqliteStateStore))
        for first in range(0, n, 3):
            for second in (0, 2):
                again = run_with_crashes(task, SqliteStateStore(), [first, second])
                self.assertEqual(again.answer, clean.answer, (first, second))
                self.assertEqual(effect_multiset(again), effect_multiset(clean), (first, second))


if __name__ == "__main__":
    unittest.main()
