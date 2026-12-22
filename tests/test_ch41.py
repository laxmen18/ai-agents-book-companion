"""Chapter 41: what runs together, partial failure, cancellation, shared
state, speculation, and the step executor under the durable kernel."""
import asyncio
import random
import sys
import threading
import time
import unittest

from tests import _path  # noqa: F401

if sys.version_info < (3, 11):                      # TaskGroup and except*
    raise unittest.SkipTest("Chapter 41's code needs Python 3.11")

import model
import fakes
import durable
from concurrency import (AtomicBudget, Branch, CancelScope, CancelToken, Conflict, Context,
                         WavePolicy, execute_step, independent, keep_all, may_speculate, merge,
                         policy_for, prefer_highest_confidence, raise_conflict, shielded,
                         step_context, waves, worth_speculating)
from durable import Cancelled, Config, RunState, RunStatus, load, work
from model import ToolCall
from store import SqliteStateStore
from crashtest import (Task, RUN_ID, run_to_completion,
                       test_resumption_at_every_boundary as resumption_at_every_boundary)
from policies import from_transcript
from support_desk import World, make_tools, refund_agent, GOAL
import workbench
from workbench import Bench


def call(i, name, **args) -> ToolCall:
    return ToolCall(str(i), name, args)


def read(i, path):
    return call(i, "read_file", path=path)


def write(i, path, text="new\n"):
    return call(i, "write_file", path=path, text=text)


def setup(read_s=0.05, **plane_kw):
    bench = Bench(read_s=read_s)
    tools = workbench.plane(bench, **plane_kw)
    return bench, tools, step_context(tools, workbench.capability(tools))


def run(ctx, calls, scope=None):
    return asyncio.run(execute_step(ctx, calls, scope or CancelScope(CancelToken())))


def ids(ws):
    return [[c.id for c in w] for w in ws]


class Waves(unittest.TestCase):
    def setUp(self):
        self.bench, self.tools, self.ctx = setup()

    def test_the_three_turns_of_section_41_2_1(self):
        reads = [read(1, "a.py"), read(2, "b.py"), read(3, "c.py")]
        self.assertEqual(ids(waves(reads, self.tools)), [["1", "2", "3"]])
        rmr = [read(1, "a.py"), write(2, "a.py"), read(3, "a.py")]
        self.assertEqual(ids(waves(rmr, self.tools)), [["1"], ["2"], ["3"]])
        flow = [call(1, "write_file", path="t", text="open"),
                call(2, "read_file", path="${1.written}"),
                call(3, "read_file", path="${1.written}")]
        self.assertEqual(ids(waves(flow, self.tools)), [["1"], ["2", "3"]])

    def test_a_read_is_not_hoisted_past_a_write_it_conflicts_with(self):
        """The greedy partition as usually written puts the second read of
        a.py in the first wave, BEFORE the write the model put in front of
        it. Held calls keep what conflicts with them waiting."""
        calls = [read(1, "a.py"), write(2, "a.py", "x = 2\n"), read(3, "a.py"), read(4, "b.py")]
        self.assertEqual(ids(waves(calls, self.tools)), [["1", "4"], ["2"], ["3"]])
        out = run(self.ctx, calls)
        self.assertEqual([r.content for r in out][::2], ["x = 1\n", "x = 2\n"])

    def test_an_unannotated_write_serialises_everything_around_it(self):
        calls = [read(1, "a.py"), call(2, "send_email", to="x"), read(3, "b.py")]
        self.assertFalse(independent(calls[1], calls[2], self.tools))
        self.assertEqual(ids(waves(calls, self.tools)), [["1"], ["2"], ["3"]])

    def test_two_writes_never_share_a_wave(self):
        calls = [write(1, "a.py"), write(2, "b.py")]
        self.assertTrue(independent(*calls, self.tools))        # disjoint resources, and yet
        self.assertEqual(ids(waves(calls, self.tools)), [["1"], ["2"]])

    def test_the_partition_never_reorders_calls_that_conflict(self):
        rng = random.Random(41)
        paths = ["a.py", "b.py", "c.py"]
        for _ in range(300):
            calls = []
            for i in range(rng.randint(1, 8)):
                kind = rng.choice(["r", "r", "r", "w", "e"])
                calls.append(read(i, rng.choice(paths)) if kind == "r" else
                             write(i, rng.choice(paths)) if kind == "w" else
                             call(i, "send_email", to="x"))
            ws = waves(calls, self.tools)
            at = {c.id: k for k, w in enumerate(ws) for c in w}
            self.assertEqual(sorted(at), sorted(c.id for c in calls))      # each once
            for w in ws:
                kinds = [self.tools.effect_class(c.name) for c in w]
                self.assertTrue(all(k == "read" for k in kinds) or len(w) == 1, ids(ws))
            for i, a in enumerate(calls):
                for b in calls[i + 1:]:
                    if not independent(a, b, self.tools):
                        self.assertLess(at[a.id], at[b.id], (ids(ws), a, b))


class OneStep(unittest.TestCase):
    def test_reads_run_together(self):
        bench, tools, ctx = setup(read_s=0.08)
        t0 = time.monotonic()
        out = run(ctx, [read(1, "a.py"), read(2, "b.py"), read(3, "c.py")])
        self.assertLess(time.monotonic() - t0, 0.20)            # not 0.24
        self.assertTrue(bench.overlap("read a.py", "read c.py"))
        self.assertTrue(all(r.ok for r in out))

    def test_results_go_back_in_emission_order(self):
        bench, tools, ctx = setup(read_s=0.01)
        calls = [call(1, "slow_read", path="a.py", seconds=0.10), read(2, "b.py"),
                 write(3, "c.py"), read(4, "b.py")]
        out = run(ctx, calls)
        self.assertEqual(bench.order()[0:3], ["slow a.py", "read b.py", "read b.py"])
        self.assertEqual([r.call.id for r in out], ["1", "2", "3", "4"])
        self.assertEqual([m.tool_call_id for m in (r.as_message() for r in out)],
                         ["1", "2", "3", "4"])

    def test_a_failed_read_is_a_value_and_its_siblings_finish(self):
        bench, tools, ctx = setup()
        bench.fail.add("read b.py")
        out = run(ctx, [read(1, "a.py"), read(2, "b.py"), read(3, "c.py")])
        self.assertEqual([r.status for r in out], ["ok", "failed", "ok"])
        self.assertIn("injected failure", out[1].content)

    def test_after_a_failure_no_write_is_started(self):
        bench, tools, ctx = setup()
        bench.fail.add("read a.py")
        out = run(ctx, [read(1, "a.py"), write(2, "b.py"), read(3, "c.py"), write(4, "c.py")])
        self.assertEqual([r.status for r in out], ["failed", "skipped", "ok", "skipped"])
        self.assertIn("an earlier call in this turn failed", out[1].content)
        self.assertEqual(bench.effects, {})                     # neither write happened
        self.assertEqual(len(out), 4)                           # and every call has a result

    def test_all_or_nothing_reports_the_error_only(self):
        bench, tools, ctx = setup(read_s=0.02)
        tools.transactional = {"read_file", "slow_read"}
        self.assertIs(policy_for([read(1, "a.py")], tools), WavePolicy.ALL_OR_NOTHING)
        bench.fail.add("read b.py")
        out = run(ctx, [call(1, "slow_read", path="a.py", seconds=0.5), read(2, "b.py")])
        self.assertEqual([r.status for r in out], ["skipped", "failed"])
        self.assertEqual(ctx.shared.values, {})

    def test_no_task_outlives_the_step(self):
        bench, tools, ctx = setup()

        async def main():
            await execute_step(ctx, [read(1, "a.py"), read(2, "b.py")],
                               CancelScope(CancelToken()))
            return len(asyncio.all_tasks())
        self.assertEqual(asyncio.run(main()), 1)                # only main itself


class Cancellation(unittest.TestCase):
    def cancel_after(self, token, seconds, reason="user pressed stop"):
        threading.Timer(seconds, token.cancel_threadsafe, [reason]).start()

    def test_a_cancelled_scope_starts_nothing(self):
        bench, tools, ctx = setup()
        token = CancelToken()
        token.cancel("too late")
        with self.assertRaises(Cancelled) as caught:
            run(ctx, [read(1, "a.py")], CancelScope(token))
        self.assertEqual(str(caught.exception), "too late")
        self.assertEqual(bench.spans, [])

    def test_cancelling_a_read_stops_the_waiting(self):
        bench, tools, ctx = setup(read_s=0.01)
        token = CancelToken()
        calls = [read(1, "a.py"), write(2, "b.py"), call(3, "slow_read", path="b.py", seconds=1.0)]

        async def main():
            loop = asyncio.get_running_loop()
            loop.call_later(0.15, token.cancel, "user pressed stop")
            return await execute_step(ctx, calls, CancelScope(token))

        t0 = time.monotonic()
        with self.assertRaises(Cancelled) as caught:
            asyncio.run(main())
        self.assertLess(time.monotonic() - t0, 0.5)             # not the read's full second
        self.assertEqual(str(caught.exception), "user pressed stop")
        # What had finished goes up with the cancellation (41.4.2).
        self.assertEqual([r.call.id for r in caught.exception.finished], ["1", "2"])

    def test_an_effect_in_flight_is_finished_and_recorded_first(self):
        bench, tools, ctx = setup()
        token = CancelToken()

        async def main():
            asyncio.get_running_loop().call_later(0.05, token.cancel, "stop")
            return await execute_step(ctx, [call(1, "send_email", to="ada", seconds=0.25)],
                                      CancelScope(token))

        t0 = time.monotonic()
        with self.assertRaises(Cancelled):
            asyncio.run(main())
        self.assertGreaterEqual(time.monotonic() - t0, 0.25)    # deferred, not refused
        self.assertEqual(bench.sent, ["ada"])
        self.assertEqual(ctx.ledger.records[0]["status"], "ok")  # the outcome was written

    def test_the_shield_also_holds_against_asyncio_cancellation(self):
        bench, tools, ctx = setup()

        async def main():
            step = asyncio.ensure_future(execute_step(
                ctx, [call(1, "send_email", to="ada", seconds=0.2)], CancelScope(CancelToken())))
            await asyncio.sleep(0.05)
            step.cancel()
            try:
                await step
            except asyncio.CancelledError:
                return "cancelled", list(bench.sent), ctx.ledger.records[0]["status"]

        self.assertEqual(asyncio.run(main()), ("cancelled", ["ada"], "ok"))

    def test_a_tools_own_deadline_fails_that_call_not_the_step(self):
        bench, tools, ctx = setup(deadlines={"slow_read": 0.05})
        out = run(ctx, [call(1, "slow_read", path="a.py", seconds=0.6), read(2, "b.py")])
        self.assertEqual([r.status for r in out], ["failed", "ok"])
        self.assertIn("before its own deadline", out[0].content)

    def test_the_steps_deadline_cancels_the_step(self):
        bench, tools, ctx = setup()
        scope = CancelScope(CancelToken(), time.monotonic() + 0.05)
        with self.assertRaises(Cancelled) as caught:
            run(ctx, [call(1, "slow_read", path="a.py", seconds=0.6)], scope)
        self.assertEqual(str(caught.exception), "deadline exceeded")

    def test_a_child_never_outlives_its_parent(self):
        now = time.monotonic()
        parent = CancelScope(CancelToken(), now + 60)
        self.assertAlmostEqual(parent.child(120).deadline, now + 60, delta=0.01)
        self.assertAlmostEqual(parent.child(5).deadline, now + 5, delta=0.01)
        self.assertAlmostEqual(parent.child(None).deadline, now + 60, delta=0.01)
        self.assertIsNone(CancelScope(CancelToken()).child(None).deadline)

    def test_an_uncancellable_tool_is_not_started_without_room(self):
        bench, tools, ctx = setup()                 # legacy_settlement: up to 0.5 s
        scope = CancelScope(CancelToken(), time.monotonic() + 0.2)
        out = run(ctx, [call(1, "legacy_settlement", account="acme")], scope)
        self.assertEqual(out[0].status, "skipped")
        self.assertIn("cannot be interrupted", out[0].content)
        self.assertEqual(bench.settled, [])

    def test_once_started_it_is_waited_for(self):
        bench, tools, ctx = setup()
        token = CancelToken()

        async def main():
            asyncio.get_running_loop().call_later(0.05, token.cancel, "stop")
            return await execute_step(ctx, [call(1, "legacy_settlement", account="acme",
                                                 seconds=0.25)], CancelScope(token))
        t0 = time.monotonic()
        with self.assertRaises(Cancelled):
            asyncio.run(main())
        self.assertGreaterEqual(time.monotonic() - t0, 0.25)
        self.assertEqual(bench.settled, ["acme"])

    def test_cleanup_needs_a_scope_of_its_own(self):
        released = []

        async def release(lease):
            await asyncio.sleep(0.01)
            released.append(lease)

        async def step(use_fresh_scope: bool):
            token = CancelToken()
            scope = CancelScope(token)
            try:
                token.cancel("stop")
                scope.check()
            finally:
                cleanup = CancelScope(CancelToken(), time.monotonic() + 5.0) \
                    if use_fresh_scope else scope
                await cleanup.run(release("lease-1"))

        with self.assertRaises(Cancelled):
            asyncio.run(step(use_fresh_scope=False))
        self.assertEqual(released, [])              # the cancelled scope cancelled the cleanup
        with self.assertRaises(Cancelled):
            asyncio.run(step(use_fresh_scope=True))
        self.assertEqual(released, ["lease-1"])

    def test_shielded_defers_and_then_delivers(self):
        log = []

        async def commit():
            await asyncio.sleep(0.1)
            log.append("written")
            return "done"

        async def main():
            t = asyncio.ensure_future(shielded(commit()))
            await asyncio.sleep(0.02)
            t.cancel()
            t.cancel()                              # twice: still deferred
            try:
                await t
            except asyncio.CancelledError:
                log.append("cancelled")
        asyncio.run(main())
        self.assertEqual(log, ["written", "cancelled"])


class SharedState(unittest.TestCase):
    def searches(self, n=3):
        return [call(i, "search", query=f"q{i}", confidence=0.3 * i) for i in range(1, n + 1)]

    def test_branches_do_not_see_each_others_writes_and_merge_at_the_join(self):
        bench, tools, ctx = setup()
        ctx.resolve = lambda k, vals: (keep_all if k == "findings"
                                       else prefer_highest_confidence)(k, vals)
        run(ctx, self.searches())
        self.assertEqual(ctx.shared.get("findings"),
                         ["q1: found", "q2: found", "q3: found"])           # branch order
        self.assertEqual(ctx.shared.get("best_guess")["value"], "q3")
        self.assertEqual([m.key for m in ctx.shared.memory],
                         ["searched:q1", "searched:q2", "searched:q3"])

    def test_the_conflict_policy_has_to_be_named(self):
        bench, tools, ctx = setup()                 # default: raise_conflict
        with self.assertRaises(Conflict):
            run(ctx, self.searches(2))

    def test_a_failed_branch_merges_nothing_and_remembers_nothing(self):
        bench, tools, ctx = setup()
        ctx.resolve = keep_all
        bench.fail.add("search q2")
        out = run(ctx, self.searches())
        self.assertEqual([r.status for r in out], ["ok", "failed", "ok"])
        self.assertEqual(ctx.shared.get("findings"), ["q1: found", "q3: found"])
        self.assertEqual([m.key for m in ctx.shared.memory], ["searched:q1", "searched:q3"])

    def test_merge_order_does_not_depend_on_hashing(self):
        parent = Context()
        a, b = Branch(parent), Branch(parent)
        for k in ("zeta", "alpha", "mid"):
            a.set(k, 1)
            b.set(k, 1)
        merge([a, b], parent, raise_conflict)
        self.assertEqual(list(parent.values), ["alpha", "mid", "zeta"])
        self.assertEqual(Branch(parent).get("alpha"), 1)        # reads fall through

    def test_check_and_increment_are_one_operation(self):
        budget, granted = AtomicBudget(1000), []

        def spend():
            granted.append(sum(budget.try_spend(1) for _ in range(500)))
        threads = [threading.Thread(target=spend) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(granted), 1000)
        self.assertEqual(budget.spent, 1000)


class Speculation(unittest.TestCase):
    def test_reads_only(self):
        bench, tools, ctx = setup()
        self.assertTrue(may_speculate(read(1, "a.py"), tools))
        self.assertFalse(may_speculate(write(1, "a.py"), tools))
        self.assertFalse(may_speculate(call(1, "send_email", to="x"), tools))

    def test_the_table_of_section_41_6(self):
        rows = [("prefetch retrieval", 0.6, 0.8, 0.0004, True),
                ("tests during the next patch", 0.75, 35, 0.0, True),
                ("small model drafts, large confirms", 0.55, 1.9, 0.004, True),
                ("two search branches at depth 3", 0.5, 2.1, 0.180, False)]
        for name, p, saves, cost, expected in rows:
            self.assertEqual(worth_speculating(p, saves, cost), expected, name)
        # The third row is marginal: it flips if the guess is a little worse.
        self.assertFalse(worth_speculating(0.50, 1.9, 0.004))


def three_reads_then_answer(messages):
    if not [m for m in messages if m["role"] == "assistant"]:
        return fakes.response(calls=[("slow_read", {"path": p, "seconds": 0.15})
                                     for p in ("a.py", "b.py", "c.py")])
    return fakes.response(content="read all three")


class UnderTheKernel(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def refund(self, **cfg) -> Task:
        return Task(goal=GOAL, policy=from_transcript(refund_agent), make_world=World,
                    make_tools=make_tools, cfg=Config(**cfg))

    def test_the_parallel_kernel_gives_the_run_the_sequential_one_gives(self):
        a = run_to_completion(self.refund(), SqliteStateStore())
        b = run_to_completion(self.refund(parallel_tools=True), SqliteStateStore())
        self.assertEqual((a.status, a.answer, a.steps), (b.status, b.answer, b.steps))
        self.assertEqual(a.world.applied, b.world.applied)
        self.assertEqual([(r.tool, r.status) for r in a.effects],
                         [(r.tool, r.status) for r in b.effects])

    def test_it_passes_the_crash_suite(self):
        resumption_at_every_boundary(self.refund(parallel_tools=True), SqliteStateStore)

    def bench_task(self, policy, **cfg):
        return Task(goal="read the three files", policy=from_transcript(policy),
                    make_world=Bench, make_tools=workbench.plane,
                    cfg=Config(parallel_tools=True, **cfg))

    def test_the_reads_of_one_turn_overlap(self):
        store = SqliteStateStore()
        done = run_to_completion(self.bench_task(three_reads_then_answer), store)
        self.assertEqual(done.status, RunStatus.COMPLETED)
        bench = done.world
        self.assertTrue(bench.overlap("slow a.py", "slow c.py"))
        tool_msgs = [e for e in store.events(RUN_ID) if e.kind == "tool_results"]
        self.assertEqual(len(tool_msgs), 1)

    def cancel_mid_step(self, policy, after_s):
        store = SqliteStateStore()
        task = self.bench_task(policy)
        deps = task.deps(store)
        store.create(RunState.new(RUN_ID, goal=task.goal, principal="dev"))
        out = {}
        worker = threading.Thread(target=lambda: out.update(state=work(deps, "w", RUN_ID)))
        t0 = time.monotonic()
        worker.start()
        time.sleep(after_s)
        out["at_request"] = store.request_cancel(RUN_ID, "user pressed stop")
        worker.join(timeout=10)
        return store, out, time.monotonic() - t0

    def test_a_running_run_is_cancelled_in_the_middle_of_a_read(self):
        slow = lambda m: fakes.response(calls=[("slow_read", {"path": "a.py", "seconds": 2.0})])
        store, out, took = self.cancel_mid_step(slow, after_s=0.3)
        self.assertEqual(out["at_request"], "running")          # asked; its worker decides
        self.assertLess(took, 1.5)                              # did not wait the two seconds
        state = out["state"]
        self.assertEqual(state.status, RunStatus.CANCELLED)
        self.assertEqual(state.note, "user pressed stop")
        self.assertEqual(load(store, RUN_ID).status, RunStatus.CANCELLED)
        self.assertEqual([e.kind for e in store.events(RUN_ID)][-1], "cancelled")
        self.assertIsNone(store.claim_next("w2", ttl_s=30))     # terminal

    def test_an_effect_in_flight_is_in_the_ledger_before_the_run_is_cancelled(self):
        email = lambda m: fakes.response(calls=[("send_email", {"to": "ada", "seconds": 0.6})])
        store, out, took = self.cancel_mid_step(email, after_s=0.3)
        self.assertGreaterEqual(took, 0.6)                      # the commit was not interrupted
        self.assertEqual(out["state"].status, RunStatus.CANCELLED)
        self.assertEqual([(r.tool, r.status) for r in store.effects(RUN_ID)],
                         [("send_email", "ok")])
        self.assertEqual(store.far_side.sent, ["ada"])

    def test_a_run_nobody_holds_is_cancelled_at_once(self):
        store = SqliteStateStore()
        store.create(RunState.new("idle", goal="g", principal="p"))
        self.assertEqual(store.request_cancel("idle", "no longer wanted"), "cancelled")
        state = load(store, "idle")
        self.assertEqual((state.status, state.note), (RunStatus.CANCELLED, "no longer wanted"))
        self.assertEqual(store.request_cancel("idle", "again"), "cancelled")   # idempotent
        self.assertIsNone(store.claim_next("w", ttl_s=30))

    def test_the_sequential_kernel_notices_between_transitions(self):
        store = SqliteStateStore()
        task = self.refund()
        deps = task.deps(store)
        store.create(RunState.new(RUN_ID, goal=GOAL, principal="support"))
        rid = store.claim_next("w", ttl_s=30)
        store.db.execute("UPDATE runs SET status='created', worker_id=NULL WHERE run_id=?", (rid,))
        store.db.execute("UPDATE runs SET cancel_requested_at=1, cancel_reason='stop' "
                         "WHERE run_id=?", (rid,))
        state = work(deps, "w", RUN_ID)
        self.assertEqual(state.status, RunStatus.CANCELLED)
        self.assertEqual(store.far_side.applied, [])            # nothing was done


if __name__ == "__main__":
    unittest.main()
