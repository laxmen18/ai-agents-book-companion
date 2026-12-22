"""Chapter 18 (state machine) and Chapter 19 (harness)."""
import itertools
import unittest

from tests import _path  # noqa: F401
import model
import fakes
from agent import Agent, Budget
from machine import (S, TERMINAL, RunState, Event, UnhandledTransition, step, drive,
                     rebuild, LocalContext, RateLimited, NotReady)
from harness import Task, RunOutcome, wilson, run_once, evaluate, report, compare
from codebase_tools import make_registry, ORDERS_SERVICE
from policies import orders_debugger, flaky
from tests.test_ch09_ch11 import echo_registry

TASK = "The /orders endpoint returns 500 when the customer has no billing address."


class FakeClock:
    def __init__(self):
        self.t = 1_000.0

    def __call__(self):
        self.t += 0.5
        return self.t

    def sleep(self, s):
        self.t += s


def ctx_for(registry, *, task=TASK, **kw):
    clock = FakeClock()
    return LocalContext(task=task, instructions="Find the cause.", registry=registry,
                        model="fake", clock=clock, sleep=clock.sleep, **kw)


class Machine(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_same_behaviour_as_the_hardened_loop(self):
        # Chapter 18's claim: identical behaviour, state lifted into a value.
        fakes.use(fakes.PolicyTransport(lambda m: orders_debugger(m, use_finish=False)))
        ctx = ctx_for(make_registry(ORDERS_SERVICE))
        rs = drive(RunState(run_id="r1"), ctx)
        loop = Agent("Find the cause.", make_registry(ORDERS_SERVICE), "fake").run(TASK)
        self.assertEqual(rs.state, S.ANSWERED)
        self.assertEqual(loop.stopped_because, "answered")
        self.assertEqual(rs.answer, loop.answer)
        self.assertEqual(rs.step, loop.steps)

    def test_rebuild_from_the_event_log_reproduces_the_state(self):
        fakes.use(fakes.PolicyTransport(lambda m: orders_debugger(m, use_finish=False)))
        ctx = ctx_for(make_registry(ORDERS_SERVICE))
        live = drive(RunState(run_id="r2"), ctx)
        replayed = rebuild("r2", ctx.log, ctx)
        self.assertEqual(replayed, live)
        # and at every prefix: time travel
        for k in range(1, len(ctx.log)):
            self.assertIn(rebuild("r2", ctx.log[:k], ctx).state, set(S))

    def test_time_budget_replays_identically(self):
        # The reason step() reads event.at rather than a clock.
        fakes.use(fakes.PolicyTransport(lambda m: orders_debugger(m, use_finish=False)))
        ctx = ctx_for(make_registry(ORDERS_SERVICE), budget=Budget(max_seconds=2.0))
        live = drive(RunState(run_id="r3"), ctx)
        self.assertEqual(live.state, S.BUDGET_EXHAUSTED)
        self.assertTrue(live.note.startswith("time budget"))
        self.assertEqual(rebuild("r3", ctx.log, ctx), live)

    def test_approval_suspends_and_resumes(self):
        fakes.use(fakes.ScriptedTransport([
            fakes.response(calls=[("echo", {"text": "refund"})]),
            fakes.response(content="refunded")]))
        ctx = ctx_for(echo_registry(), approval_required=frozenset({"echo"}))
        rs = drive(RunState(run_id="r4"), ctx)
        self.assertEqual(rs.state, S.AWAITING_APPROVAL)           # process released
        with self.assertRaises(NotReady):
            drive(rs, ctx)
        ctx.decide(rs.approval_id, approved=True)
        rs = drive(rs, ctx)
        self.assertEqual((rs.state, rs.answer), (S.ANSWERED, "refunded"))
        # rebuild does not ask for approval again
        n = len(ctx.approvals)
        self.assertEqual(rebuild("r4", ctx.log, ctx), rs)
        self.assertEqual(len(ctx.approvals), n)

    def test_denial_fails_the_run_with_a_reason(self):
        fakes.use(fakes.ScriptedTransport([fakes.response(calls=[("echo", {"text": "x"})])]))
        ctx = ctx_for(echo_registry(), approval_required=frozenset({"echo"}))
        rs = drive(RunState(run_id="r5"), ctx)
        ctx.decide(rs.approval_id, approved=False)
        rs = drive(rs, ctx)
        self.assertEqual((rs.state, rs.note), (S.FAILED, "approval denied"))

    def test_rate_limit_backs_off_then_suspends_when_long(self):
        def limited(_):
            raise RateLimited(retry_after=30.0)
        fakes.use(fakes.ScriptedTransport([limited, fakes.response(content="ok")]))
        ctx = ctx_for(echo_registry())
        rs = drive(RunState(run_id="r6"), ctx)
        self.assertEqual(rs.state, S.BACKING_OFF)                 # 30s > 1s: released
        rs = drive(rs, ctx)                                        # timer fired
        self.assertEqual((rs.state, rs.answer), (S.ANSWERED, "ok"))

    def test_loop_detection_survives_the_move_to_explicit_state(self):
        same = lambda _: fakes.response(calls=[("echo", {"text": "same"})])
        fakes.use(fakes.ScriptedTransport([same] * 10))
        ctx = ctx_for(echo_registry())
        rs = drive(RunState(run_id="r7"), ctx)
        self.assertEqual((rs.state, rs.note), (S.FAILED, "loop"))
        self.assertEqual(rebuild("r7", ctx.log, ctx), rs)

    def test_every_state_event_pair_transitions_or_raises(self):
        """Section 18.5's property: never a silent no-op, never a hang."""
        c = model.Completion(model.Message("assistant", "a"), "stop", 1, 1)
        events = [Event("start", 0, task="t"), Event("completion", 1, completion=c),
                  Event("rate_limited", 1, retry_after=1), Event("timer", 2),
                  Event("approved", 2), Event("denied", 2), Event("tool_results", 2),
                  Event("nonsense", 2)]
        ctx = ctx_for(echo_registry())
        for state, ev in itertools.product(S, events):
            rs = RunState(run_id="p", state=state)
            before = rs.state
            try:
                out = step(rs, ev, ctx)
            except UnhandledTransition:
                continue
            self.assertIn(out.state, set(S))
            self.assertFalse(state in TERMINAL, f"{state} accepted {ev.kind}")
            self.assertNotEqual(out.state, before, f"{state} on {ev.kind} did nothing")


class Harness(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_wilson_matches_published_values(self):
        lo, hi = wilson(10, 20)
        self.assertAlmostEqual(lo, 0.2993, places=3)
        self.assertAlmostEqual(hi, 0.7007, places=3)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))
        lo, hi = wilson(0, 20)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.1611, places=3)

    def test_a_crash_is_a_failed_run(self):
        class Dies:
            def run(self, prompt):
                raise RuntimeError("boom")
        o = run_once(Dies, Task("t", "p", lambda a: True))
        self.assertEqual((o.passed, o.stopped_because), (False, "crash"))

    def test_end_to_end_on_the_fixture(self):
        task = Task("orders-500", TASK, lambda a: "util/addr.py" in a and "format_address" in a)
        seeds = itertools.count()

        def factory(p_wrong):
            def make():
                transport = fakes.PolicyTransport(flaky(orders_debugger, p_wrong, next(seeds)))
                prefix = f"fake-{id(transport)}"
                fakes.use(transport, prefix=prefix)
                return Agent("Find the cause.", make_registry(ORDERS_SERVICE), prefix)
            return make

        good = report(evaluate(factory(0.1), [task], n=40, concurrency=1), 3.0, 15.0, "good")
        bad = report(evaluate(factory(0.6), [task], n=40, concurrency=1), 3.0, 15.0, "bad")
        self.assertGreater(good["success_rate"], bad["success_rate"])
        self.assertEqual(good["crashes"], 0)
        self.assertIn("significant", compare(good, bad))
        self.assertIsNotNone(good["cost_per_success"])


if __name__ == "__main__":
    unittest.main()
