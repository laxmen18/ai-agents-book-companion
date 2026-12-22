"""Section 40.4: who gets the next worker, and when a run gives one back."""
import importlib.util
import unittest

from tests import _path  # noqa: F401
from tests._path import COMPANION
import model
import durable
from durable import RunState, RunStatus, work
from scheduler import Claim, SchedConfig, Scheduler
from store import SqliteStateStore
from crashtest import Task
from support_desk import World, make_tools, refund_agent, GOAL
from policies import from_transcript


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, COMPANION / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ClaimOrder(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        durable.CLOCK = lambda: self.t[0]
        self.store = SqliteStateStore(install_blobs=False)

    def tearDown(self):
        durable.CLOCK = lambda: __import__("time").time()

    def add(self, rid, priority=0):
        self.t[0] += 1
        self.store.create(RunState.new(rid, goal="", principal="p"), priority=priority)

    def test_priority_then_least_recently_served_then_age(self):
        for rid in ("a", "b", "c"):
            self.add(rid)
        self.add("urgent", priority=10)
        order = []
        for _ in range(8):
            self.t[0] += 1
            rid = self.store.claim_next("w", ttl_s=30)
            order.append(rid)
            if rid == "urgent":
                self.store.db.execute("UPDATE runs SET status='completed' WHERE run_id='urgent'")
            else:
                self.store.yield_run(rid, "w")
        self.assertEqual(order, ["urgent", "a", "b", "c", "a", "b", "c", "a"])

    def test_a_newcomer_goes_ahead_of_runs_that_have_had_a_turn(self):
        self.add("old")
        self.store.claim_next("w", ttl_s=30)
        self.store.yield_run("old", "w")
        self.add("new")
        self.assertEqual(self.store.claim_next("w", ttl_s=30), "new")

    def test_only_the_holder_can_yield(self):
        self.add("a")
        self.store.claim_next("w1", ttl_s=30)
        self.assertFalse(self.store.yield_run("a", "w2"))
        self.assertTrue(self.store.yield_run("a", "w1"))
        self.assertFalse(self.store.yield_run("a", "w1"))       # no longer held
        self.assertEqual([e.kind for e in self.store.events("a")],
                         ["created", "claimed", "yielded"])

    def test_when_to_give_a_worker_back(self):
        self.add("mine")
        self.store.claim_next("w", ttl_s=30)
        both = Scheduler(self.store, SchedConfig(max_steps_per_claim=10))
        claim = Claim("mine", priority=0, steps=3)
        self.assertFalse(both.should_yield(claim))              # nobody is waiting
        claim.steps = 10
        self.assertFalse(both.should_yield(claim))              # still nobody: keep going
        self.add("peer")
        self.assertTrue(both.should_yield(claim))               # fairness
        claim.steps = 3
        self.assertFalse(both.should_yield(claim))              # the quantum is not used up
        self.add("urgent", priority=10)
        self.assertTrue(both.should_yield(claim))               # preemption, at once
        self.assertFalse(Scheduler(self.store, SchedConfig(10, preempt=False))
                         .should_yield(claim))
        never = Scheduler(self.store, SchedConfig(None, preempt=False))
        claim.steps = 10_000
        self.assertFalse(never.should_yield(claim))


class WorkersThatYield(unittest.TestCase):
    def test_two_runs_share_one_worker_and_both_finish_correctly(self):
        model.clear_routes()
        store = SqliteStateStore()
        worlds = {}
        task = Task(goal=GOAL, policy=from_transcript(refund_agent), make_world=World,
                    make_tools=make_tools)
        deps = task.deps(store)
        for rid in ("r1", "r2"):
            store.create(RunState.new(rid, goal=GOAL, principal="support"))
        sched = Scheduler(store, SchedConfig(max_steps_per_claim=2))
        order, finished = [], {}
        for _ in range(60):
            rid = store.db.execute(
                "SELECT run_id FROM runs WHERE status IN ('created', 'suspended') "
                "ORDER BY COALESCE(yielded_at, 0), created_at LIMIT 1").fetchone()
            if rid is None:
                break
            state = work(deps, "w", scheduler=sched)
            order.append(state.run_id)
            if state.status is RunStatus.COMPLETED:
                finished[state.run_id] = state
        self.assertEqual(set(finished), {"r1", "r2"})
        self.assertGreater(len(order), 4)                       # they took turns
        self.assertEqual(order[:4], ["r1", "r2", "r1", "r2"])
        for rid in ("r1", "r2"):
            kinds = [e.kind for e in store.events(rid)]
            self.assertGreaterEqual(kinds.count("yielded"), 2)
            self.assertEqual(kinds.count("yielded") + 1, kinds.count("claimed"))
        # One world served both runs: each effect happened once per run.
        applied = [tool for tool, _ in store.far_side.applied]
        self.assertEqual(applied.count("create_refund"), 2)
        self.assertEqual(applied.count("send_email"), 2)


class StarvationSimulation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sim = load_script("ch40_starvation")

    def tearDown(self):
        durable.CLOCK = lambda: __import__("time").time()

    def run_cfg(self, cfg, seed=1, **kw):
        return self.sim.simulate(self.sim.workload(seed), cfg, **kw)

    def test_it_is_deterministic(self):
        cfg = SchedConfig(10, preempt=False)
        self.assertEqual(self.run_cfg(cfg), self.run_cfg(cfg))

    def test_every_run_finishes_and_no_work_is_lost(self):
        waits, turn, bg_turn, bg_last, yields = self.run_cfg(SchedConfig(5, preempt=True))
        self.assertEqual(len(waits), 10)
        self.assertTrue(all(w >= 0 for w in waits))
        total = sum(sum(r["steps"]) for r in self.sim.workload(1))
        self.assertGreaterEqual(bg_last * 8, total * 0.9)       # eight workers, busy

    def test_holding_a_run_until_it_stops_starves_the_newcomers(self):
        held = self.run_cfg(SchedConfig(None, preempt=False))
        fair = self.run_cfg(SchedConfig(10, preempt=False))
        pre = self.run_cfg(SchedConfig(None, preempt=True))
        self.assertGreater(max(held[0]), 4 * max(fair[0]))
        self.assertLess(max(pre[0]), max(fair[0]))
        self.assertEqual(held[4], 0)
        self.assertLess(pre[4], fair[4])                        # and with far fewer yields


if __name__ == "__main__":
    unittest.main()
