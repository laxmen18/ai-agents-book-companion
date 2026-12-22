"""Chapter 42: queues, tenants, a quota in tokens, timers, dead letters,
admission, and the worker loop that uses all of them."""
import json
import random
import threading
import time
import unittest

from tests import _path  # noqa: F401
import model
import fakes
import durable
from durable import ConcurrentModification, RunState, RunStatus, load
from queues import (Admission, AdmissionConfig, AdmissionDeps, Class, DEGRADATION_LADDER,
                    DLQReason, Heartbeat, OutputEstimator, RunLimiter, RunRequest, SystemHealth,
                    Tenant, TenantQuota, Tenants, Timers, TokenBucket, WorkerConfig, WorkerDeps,
                    admit, concurrency_cap, dead_letter, dead_letters, degrade, ladder_for,
                    on_rate_limited, replay, submit, worker_loop)
from scheduler import SchedConfig, Scheduler
from store import SqliteStateStore
from crashtest import Task
from policies import from_transcript
from support_desk import World, make_tools, refund_agent, GOAL


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class VirtualTime(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        durable.CLOCK = self.clock
        self.store = SqliteStateStore(install_blobs=False)

    def tearDown(self):
        durable.CLOCK = lambda: time.time()

    def add(self, rid, **kw):
        self.clock.advance(1)
        self.store.create(RunState.new(rid, goal="g", principal="p"), **kw)


class Buckets(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.bucket = TokenBucket(400_000, 400_000 / 60, self.clock)

    def test_reserve_on_an_estimate_and_settle_the_truth(self):
        b = self.bucket
        self.assertTrue(b.reserve("a", 120_000))
        self.assertEqual(b.available, 280_000)
        b.settle("a", 59_000)                       # over-estimated: 61k comes back
        self.assertEqual(b.available, 341_000)
        self.assertEqual(b.reserved, {})

    def test_an_underestimate_is_charged_against_the_future(self):
        b = TokenBucket(10_000, 100, self.clock)
        self.assertTrue(b.reserve("a", 8_000))
        b.settle("a", 14_000)
        self.assertEqual(b.available, -4_000)
        self.assertFalse(b.reserve("b", 1))
        self.assertEqual(b.wait_s(1_000), 50.0)
        self.clock.advance(50)
        self.assertTrue(b.reserve("b", 1_000))

    def test_settling_on_the_failure_path_gives_everything_back(self):
        b = self.bucket
        for i in range(3):
            self.assertTrue(b.reserve(f"c{i}", 130_000))
        self.assertFalse(b.reserve("c3", 130_000))  # 10k left
        for i in range(3):
            b.settle(f"c{i}", 0)                    # the provider errored; nothing was used
        self.assertEqual(b.available, 400_000)

    def test_a_bucket_that_is_never_settled_drains_to_nothing(self):
        b = TokenBucket(100_000, 0.0, self.clock)   # no refill, to see it plainly
        granted = sum(b.reserve(f"c{i}", 30_000) for i in range(10))
        self.assertEqual(granted, 3)
        self.assertEqual(len(b.reserved), 3)        # held, by calls that failed long ago

    def test_a_call_larger_than_the_bucket_is_not_starved_forever(self):
        b = TokenBucket(100_000, 1000, self.clock)
        self.assertTrue(b.reserve("big", 180_000))  # clamped to the capacity
        self.assertEqual(b.available, 0)
        b.settle("big", 180_000)
        self.assertEqual(b.available, -80_000)      # and paid for afterwards

    def test_a_429_empties_the_bucket_and_the_wait_is_the_servers_number(self):
        b = self.bucket
        self.assertEqual(on_rate_limited(12.0, b), 12.0)        # exactly: no jitter
        self.assertEqual(b.available, 0.0)
        self.assertEqual(on_rate_limited(None, b), 5.0)
        b.available = -500.0
        on_rate_limited(1.0, b)
        self.assertEqual(b.available, -500.0)       # never forgives a debt

    def test_a_tenants_floor_cannot_be_drained_by_another(self):
        q = TenantQuota(120_000, ["acme", "bolt", "core"], floor_share=0.5, clock=self.clock)
        self.assertEqual(q.own["acme"].capacity, 20_000)
        self.assertEqual(q.shared.capacity, 60_000)
        took = sum(q.reserve("acme", f"a{i}", 10_000) for i in range(20))
        self.assertEqual(took, 8)                   # its own 20k and all 60k of the shared
        self.assertTrue(q.reserve("bolt", "b0", 20_000))        # bolt's floor is untouched
        self.assertFalse(q.reserve("bolt", "b1", 1_000))
        self.assertAlmostEqual(q.refusal_rate(), 13 / 22)
        q.settle("a0", 2_000)
        self.assertEqual(q.own["acme"].available, 8_000)

    def test_the_estimator_learns_what_this_kind_of_call_produces(self):
        est = OutputEstimator()
        self.assertEqual(est.estimate("m", True, 32_000), 32_000)       # no history: the cap
        rng = random.Random(42)
        outputs = [int(rng.lognormvariate(7.0, 1.0)) for _ in range(400)]
        over_cap = over_p80 = under = 0
        for n in outputs:
            guess = est.estimate("m", True, 32_000)
            over_cap += max(0, 32_000 - n)
            over_p80 += max(0, guess - n)
            under += n > guess
            est.observe("m", True, n)
        self.assertLess(over_p80, over_cap / 5)     # most of the over-reservation is gone
        self.assertLess(under / len(outputs), 0.30)  # at the price of guessing low sometimes
        self.assertEqual(est.estimate("m", False, 32_000), 32_000)      # keyed by reasoning


class TenantsAndClasses(VirtualTime):
    def setUp(self):
        super().setUp()
        self.tenants = Tenants(self.store, pool_size=8)

    def test_the_cap_is_a_floor_with_borrowing(self):
        t = Tenant("acme", plan_max_concurrent=8)
        self.assertEqual(concurrency_cap(t, 8, 4), 2)           # the example in 42.3.2
        self.assertEqual(concurrency_cap(t, 8, 1), 8)           # alone: the whole pool
        self.assertEqual(concurrency_cap(t, 8, 20), 1)          # never less than one
        self.assertEqual(concurrency_cap(Tenant("x", plan_max_concurrent=3), 8, 1), 3)
        self.assertEqual(concurrency_cap(Tenant("x", reserved=5), 8, 4), 5)

    def test_a_backfill_cannot_take_every_worker(self):
        for i in range(40):
            self.add(f"acme-{i}", tenant="acme")
        self.add("bolt-0", tenant="bolt")
        claimed = [self.store.claim_next(f"w{i}", 600, at_cap=self.tenants.at_cap)
                   for i in range(8)]
        by_tenant = [c.split("-")[0] for c in claimed if c]
        self.assertEqual(by_tenant.count("acme"), 4)            # 8 workers, 2 tenants
        self.assertEqual(by_tenant.count("bolt"), 1)
        self.assertEqual(claimed.count(None), 3)                # idle, and not acme's
        # Without the cap, bolt's one run waits behind forty.
        other = SqliteStateStore(install_blobs=False)
        for i in range(40):
            other.create(RunState.new(f"acme-{i}", goal="g", principal="p"), tenant="acme")
        other.create(RunState.new("bolt-0", goal="g", principal="p"), tenant="bolt")
        self.assertNotIn("bolt-0", [other.claim_next(f"w{i}", 600) for i in range(8)])

    def test_borrowing_when_the_other_tenant_is_idle(self):
        for i in range(10):
            self.add(f"acme-{i}", tenant="acme")
        claimed = [self.store.claim_next(f"w{i}", 600, at_cap=self.tenants.at_cap)
                   for i in range(8)]
        self.assertEqual(claimed.count(None), 0)                # one active tenant: all eight

    def test_a_worker_serves_the_classes_it_was_given(self):
        self.add("b1", cls="batch")
        self.add("i1", cls="interactive")
        self.add("d1", cls="dlq")
        self.assertEqual(self.store.claim_next("w", 30, classes=("interactive",)), "i1")
        self.assertIsNone(self.store.claim_next("w", 30, classes=("interactive",)))
        self.assertEqual(self.store.claim_next("w", 30, classes=("interactive", "batch")), "b1")
        self.assertIsNone(self.store.claim_next("w", 30, classes=("interactive", "batch",
                                                                  "retry")))

    def test_a_deferred_run_cannot_be_claimed_early(self):
        self.add("later", not_before=self.clock.t + 3600)
        self.assertIsNone(self.store.claim_next("w", 30))
        self.clock.advance(3598)
        self.assertIsNone(self.store.claim_next("w", 30))
        self.clock.advance(2)
        self.assertEqual(self.store.claim_next("w", 30), "later")

    def test_releasing_a_lease_is_not_a_reclaim(self):
        self.add("r")
        for i in range(6):                          # six rolling deploys
            self.assertEqual(self.store.claim_next(f"w{i}", 60), "r")
            self.assertTrue(self.store.release_lease("r", f"w{i}"))
        self.assertEqual(self.store.row("r")["reclaims"], 0)
        self.assertFalse(self.store.release_lease("r", "w0"))   # not held: a no-op
        # A crash is different: the lease has to run out, and it counts.
        self.store.claim_next("w", 60)
        self.assertIsNone(self.store.claim_next("w2", 60))
        self.clock.advance(61)
        self.assertEqual(self.store.claim_next("w2", 60), "r")
        self.assertEqual(self.store.row("r")["reclaims"], 1)

    def test_durable_bytes_are_counted_per_tenant(self):
        self.add("a", tenant="acme")
        self.add("b", tenant="bolt")
        first = self.tenants.state_bytes("acme")
        self.assertGreater(first, 50)
        self.store.claim_next("w", 30, run_id="a")
        self.assertGreater(self.tenants.state_bytes("acme"), first)
        self.assertEqual(self.tenants.state_bytes("bolt"), first)
        self.tenants.put(Tenant("acme", max_state_bytes=first))
        self.assertTrue(self.tenants.state_bytes_exceeded("acme"))
        self.assertFalse(self.tenants.state_bytes_exceeded("bolt"))


class Progress(VirtualTime):
    def test_a_renewed_lease_is_not_progress(self):
        from queues import stuck
        from durable import Lease
        self.add("r")
        self.store.claim_next("w", 60)
        for _ in range(12):                         # ten minutes of healthy heartbeats
            self.clock.advance(50)
            self.store.renew(Lease("r", "w", 0.0), ttl_s=60)
        self.assertEqual(stuck(self.store, for_s=300), ["r"])
        self.assertIsNone(self.store.claim_next("w2", 60))      # and nobody can take it
        self.assertEqual(stuck(self.store, for_s=900), [])

    def test_a_429_is_not_a_step(self):
        """Section 42.5.2: it never happened. The run backs off for exactly
        the time the provider named and its step counter does not move."""
        import machine
        from durable import Config, Deps, Gateway, SimplePolicy, work
        from support_desk import World, make_tools, refund_agent, GOAL
        from policies import from_transcript
        model.clear_routes()
        calls = {"n": 0}

        class Throttled(Gateway):
            def complete(self, req, cap):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise machine.RateLimited(retry_after=17.0)
                return super().complete(req, cap)

        fakes.use(fakes.PolicyTransport(from_transcript(refund_agent)), prefix="fake-t")
        tools = make_tools(World())
        deps = Deps(store=self.store, tools=tools, gateway=Throttled("fake-t"),
                    policy=SimplePolicy(tools), cfg=Config())
        self.store.create(RunState.new("r", goal=GOAL, principal="support"))
        state = work(deps, "w", "r")
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertEqual(state.step, 1)                         # one real turn so far
        self.assertEqual(self.store.row("r")["resume_at"], self.clock.t + 17.0)
        self.assertIsNone(self.store.claim_next("w", 30))       # not a second early
        self.clock.advance(17.0)
        state = work(deps, "w", "r")
        self.assertEqual(state.status, RunStatus.COMPLETED)


class TimersTest(VirtualTime):
    def setUp(self):
        super().setUp()
        self.timers = Timers(self.store)

    def sleeping(self, rid):
        self.add(rid)
        self.store.claim_next("w", 30, run_id=rid)
        self.store.db.execute("UPDATE runs SET status='suspended', worker_id=NULL, "
                              "resume_at=NULL WHERE run_id=?", (rid,))

    def test_never_early_and_then_once(self):
        self.sleeping("r")
        self.timers.set("t1", "r", self.clock.t + 3 * 86400, "poll")
        self.assertEqual(self.timers.sweep(), [])
        self.clock.advance(3 * 86400 - 1)
        self.assertEqual(self.timers.sweep(), [])
        self.assertIsNone(self.store.claim_next("w", 30))
        self.clock.advance(1)
        self.assertEqual(self.timers.sweep(), [("r", "poll", {})])
        self.assertEqual(self.timers.sweep(), [])               # fired is fired
        self.assertEqual(self.store.claim_next("w", 30), "r")

    def test_waking_twice_is_waking_once(self):
        self.sleeping("r")
        at = self.clock.t
        self.timers.wake("r", "poll", at)
        self.timers.wake("r", "poll", at + 50)                  # a later duplicate
        self.assertEqual(self.store.row("r")["resume_at"], at)
        self.assertEqual(len(self.store.events("r")), 2)        # and it wrote no events

    def test_a_deadline_asks_the_run_to_stop(self):
        self.sleeping("r")
        self.timers.set("d1", "r", self.clock.t + 10, "deadline")
        self.clock.advance(11)
        self.timers.sweep()
        self.assertEqual(self.store.cancel_requested("r"), "deadline reached")

    def test_a_backlog_is_spread_and_swept_in_batches(self):
        for i in range(30):
            self.sleeping(f"r{i}")
            self.timers.set(f"t{i}", f"r{i}", self.clock.t, "poll")
        self.clock.advance(3600)                    # the sweeper was down for an hour
        first = self.timers.sweep(limit=10, spread_s=60)
        self.assertEqual(len(first), 10)
        claimable = lambda: self.store.db.execute(
            "SELECT COUNT(*) FROM runs WHERE status='suspended' AND resume_at <= ?",
            (self.clock.t,)).fetchone()[0]
        self.assertEqual(claimable(), 1)            # not ten at once
        self.clock.advance(60)
        self.assertEqual(claimable(), 10)
        self.assertEqual(len(self.timers.sweep(limit=100)), 20)

    def test_the_timer_is_not_marked_fired_unless_the_run_was_woken(self):
        self.sleeping("r")
        self.timers.set("t1", "r", self.clock.t, "poll")
        self.clock.advance(1)
        boom = lambda *a: (_ for _ in ()).throw(RuntimeError("the process died here"))
        original, self.timers.wake = self.timers.wake, boom
        with self.assertRaises(RuntimeError):
            self.timers.sweep()
        self.timers.wake = original
        self.assertEqual(self.timers.sweep(), [("r", "poll", {})])       # still due


class DeadLetters(VirtualTime):
    def test_a_dead_letter_carries_the_state_that_broke_it(self):
        self.add("r", cls="interactive")
        letter = dead_letter(self.store, "r", DLQReason.UNPARSEABLE, "KeyError: 'plan'")
        self.assertTrue(letter.replayable)
        self.assertEqual(self.store.row("r")["class"], "dlq")
        state = load(self.store, "r")
        self.assertEqual(state.status, RunStatus.SUSPENDED)     # not FAILED: the task did not fail
        self.assertIn("dead letter: unparseable", state.resume.reason)
        snapshot = json.loads(self.store.blobs.get(letter.state_snapshot_uri[5:]))
        self.assertEqual(snapshot["row"]["run_id"], "r")
        self.assertEqual([l.run_id for l in dead_letters(self.store)], ["r"])
        self.assertIsNone(self.store.claim_next("w", 30))       # no worker serves the DLQ

    def test_replay_puts_it_back_where_it_came_from(self):
        self.add("r", cls="interactive")
        self.store.db.execute("UPDATE runs SET reclaims=4 WHERE run_id='r'")
        dead_letter(self.store, "r", DLQReason.POISON, "reclaimed 4 times")
        self.assertTrue(replay(self.store, "r"))
        row = self.store.row("r")
        self.assertEqual((row["class"], row["reclaims"]), ("interactive", 0))
        self.assertEqual(self.store.claim_next("w", 30, classes=("interactive",)), "r")
        self.assertEqual(dead_letters(self.store), [])
        self.assertFalse(replay(self.store, "r"))               # nothing left to replay

    def test_what_cannot_be_replayed_stays(self):
        self.add("r")
        dead_letter(self.store, "r", DLQReason.RUNTIME_ERROR, "x", replayable=False)
        self.assertFalse(replay(self.store, "r"))
        self.assertEqual(self.store.row("r")["class"], "dlq")


class AdmissionTest(VirtualTime):
    def setUp(self):
        super().setUp()
        self.tenants = Tenants(self.store, pool_size=8)
        self.quota = TenantQuota(100_000, ["acme"], clock=self.clock)
        self.health = SystemHealth(self.store, self.quota)
        self.deps = AdmissionDeps(self.store, self.tenants,
                                  AdmissionConfig({Class.INTERACTIVE: 5.0, Class.BATCH: 300.0},
                                                  defer_s=3600.0))

    def waiting(self, cls, seconds):
        self.add(f"old-{cls}-{seconds}", cls=cls)
        self.clock.advance(seconds)

    def req(self, interactive=True):
        return RunRequest(tenant="acme", goal="g", interactive=interactive)

    def test_age_of_the_head_not_depth(self):
        self.assertEqual(self.health.oldest_runnable_age(Class.INTERACTIVE), 0.0)
        self.waiting("interactive", 7)
        self.assertEqual(self.health.oldest_runnable_age(Class.INTERACTIVE), 7.0)
        self.assertEqual(self.health.oldest_runnable_age(Class.BATCH), 0.0)
        for i in range(400):                        # a deep queue of young runs is not older
            self.store.create(RunState.new(f"n{i}", goal="g", principal="p"), cls="interactive")
        self.assertEqual(self.health.oldest_runnable_age(Class.INTERACTIVE), 7.0)

    def test_the_four_responses(self):
        self.assertEqual(admit(self.req(), self.health, self.deps),
                         Admission.accept(Class.INTERACTIVE))
        self.waiting("interactive", 7)              # past the 5 s target, under twice it
        degraded = admit(self.req(), self.health, self.deps)
        self.assertTrue(degraded.accepted)
        self.assertEqual(degraded.degrade, (DEGRADATION_LADDER[0],))
        self.clock.advance(5)                       # 12 s: past twice the target
        shed = admit(self.req(), self.health, self.deps)
        self.assertFalse(shed.accepted)
        self.assertEqual(shed.reason, "system at capacity")
        self.assertIsNotNone(shed.retry_after)
        self.waiting("batch", 400)                  # batch is deferred, not shed
        deferred = admit(self.req(interactive=False), self.health, self.deps)
        self.assertTrue(deferred.accepted)
        self.assertEqual(deferred.not_before, self.clock.t + 3600)

    def test_a_tenant_over_its_storage_quota_is_refused(self):
        self.add("a", tenant="acme")
        self.tenants.put(Tenant("acme", max_state_bytes=10))
        out = admit(self.req(), self.health, self.deps)
        self.assertEqual((out.accepted, out.reason, out.retry_after),
                         (False, "storage quota exceeded", None))

    def test_the_ladder_goes_down_as_the_quota_refuses_more(self):
        rungs = lambda: [r[0] for r in ladder_for(self.health)]
        self.assertEqual(rungs(), ["branch_width"])
        self.quota.attempts, self.quota.refusals = 100, 6
        self.assertEqual(rungs(), ["branch_width"])
        self.quota.refusals = 12
        self.assertEqual(rungs(), ["branch_width", "consistency_samples"])
        self.quota.refusals = 45
        self.assertEqual(rungs(), [r[0] for r in DEGRADATION_LADDER])

    def test_a_rung_lowers_a_setting_and_never_raises_one(self):
        cfg = {"branch_width": 2, "model": "large", "max_steps": 40}
        out = degrade(cfg, DEGRADATION_LADDER)
        self.assertEqual(out, {"branch_width": 2, "consistency_samples": 1,
                               "model": "medium", "max_steps": 20})

    def test_what_admission_decided_is_on_the_run(self):
        self.waiting("interactive", 7)
        out = submit(self.req(), "new", self.health, self.deps)
        self.assertTrue(out.accepted)
        events = self.store.events("new")
        self.assertEqual([e.kind for e in events], ["created", "admitted"])
        self.assertEqual(events[1].payload["degrade"], [list(DEGRADATION_LADDER[0])])
        self.assertEqual(self.store.row("new")["class"], "interactive")
        self.assertEqual(load(self.store, "new").status, RunStatus.CREATED)
        self.clock.advance(60)
        refused = submit(self.req(), "newer", self.health, self.deps)
        self.assertFalse(refused.accepted)
        with self.assertRaises(TypeError):
            self.store.row("newer")                 # a refused run does not exist


class Workers(unittest.TestCase):
    def setUp(self):
        model.clear_routes()
        self.store = SqliteStateStore()
        self.task = Task(goal=GOAL, policy=from_transcript(refund_agent), make_world=World,
                         make_tools=make_tools)
        self.agent = self.task.deps(self.store)
        self.tenants = Tenants(self.store, pool_size=2)

    def deps(self, **kw):
        return WorkerDeps(store=self.store, agent=self.agent,
                          scheduler=Scheduler(self.store, SchedConfig(3)),
                          tenants=self.tenants, health=SystemHealth(self.store), **kw)

    def create(self, n, tenant="acme"):
        for i in range(n):
            self.store.create(RunState.new(f"{tenant}-{i}", goal=GOAL, principal="support"),
                              tenant=tenant)

    def run_workers(self, deps, n=2, until=None, timeout=20.0, **cfg):
        threads = [threading.Thread(target=worker_loop, args=(
            WorkerConfig(f"w{i}", idle_poll_s=0.01, **cfg), deps)) for i in range(n)]
        for t in threads:
            t.start()
        t0 = time.monotonic()
        until = until or (lambda: self.store.db.execute(
            "SELECT COUNT(*) FROM runs WHERE status IN ('created','running') "
            "OR (status='suspended' AND resume_at IS NOT NULL)").fetchone()[0] == 0)
        while not until() and time.monotonic() - t0 < timeout:
            time.sleep(0.02)
        deps.shutdown.set()
        for t in threads:
            t.join(timeout=10)
        return time.monotonic() - t0

    def statuses(self):
        return dict(self.store.db.execute("SELECT status, COUNT(*) FROM runs GROUP BY status"))

    def test_two_workers_six_runs_two_tenants(self):
        self.create(4, "acme")
        self.create(2, "bolt")
        deps = self.deps()
        self.run_workers(deps)
        self.assertEqual(self.statuses(), {"completed": 6})
        applied = [tool for tool, _ in self.store.far_side.applied]
        self.assertEqual(applied.count("create_refund"), 6)     # each run's effects, once
        self.assertEqual(applied.count("send_email"), 6)
        kinds = [e.kind for e in self.store.events("acme-0")]
        self.assertIn("yielded", kinds)                         # they took turns (40.4)
        self.assertEqual(len(deps.health.finished), 6)

    def test_a_run_that_cannot_afford_its_turn_gives_the_worker_back(self):
        self.create(2)
        # A reservation is the prompt plus the output cap, and the cap here is
        # nearly the whole of each bucket: a turn fits only when its bucket
        # is full, so runs keep finding the quota a little short.
        quota = TenantQuota(tokens_per_minute=60_000, tenants=["acme"])   # 500/s per bucket
        limiter = RunLimiter(quota, self.store, max_output=30_000)
        deps = self.deps(limiter=limiter)
        self.run_workers(deps, timeout=40)
        self.assertEqual(self.statuses(), {"completed": 2})
        self.assertGreater(quota.refusals, 0)
        self.assertEqual(limiter.open, {})                      # every reservation settled
        self.assertEqual(sum(len(b.reserved) for b in (*quota.own.values(), quota.shared)), 0)
        waited = [e for rid in ("acme-0", "acme-1") for e in self.store.events(rid)
                  if e.kind == "yielded"]
        self.assertTrue(waited)

    def test_a_run_reclaimed_too_often_goes_to_the_dead_letter_queue(self):
        self.create(1)
        self.store.db.execute("UPDATE runs SET reclaims=4")
        deps = self.deps()
        self.run_workers(deps, until=lambda: bool(dead_letters(self.store)))
        letter = dead_letters(self.store)[0]
        self.assertEqual((letter.reason, letter.attempts), (DLQReason.POISON, 5))
        self.assertEqual(self.store.far_side.applied, [])       # nobody stepped it again

    def test_a_run_whose_state_will_not_load_does_not_kill_the_worker(self):
        self.create(2)
        self.store.db.execute("UPDATE run_events SET payload='{not json' "
                              "WHERE run_id='acme-0' AND seq=1")
        deps = self.deps()
        self.run_workers(deps, until=lambda: self.statuses().get("completed") == 1
                         and bool(dead_letters(self.store)))
        letter = dead_letters(self.store)[0]
        self.assertEqual((letter.run_id, letter.reason), ("acme-0", DLQReason.UNPARSEABLE))
        self.assertEqual(load(self.store, "acme-1").status, RunStatus.COMPLETED)

    def test_a_task_that_fails_is_not_a_dead_letter(self):
        self.create(1)
        self.agent.policy.limits["steps"] = 2       # the task cannot finish in two steps
        deps = self.deps()
        self.run_workers(deps)
        self.assertEqual(self.statuses(), {"failed": 1})
        self.assertEqual(dead_letters(self.store), [])

    def test_a_tenant_over_its_byte_quota_is_suspended_not_killed(self):
        self.create(1)
        self.tenants.put(Tenant("acme", max_state_bytes=2_500))
        deps = self.deps()
        self.run_workers(deps, until=lambda: self.statuses().get("suspended") == 1)
        state = load(self.store, "acme-0")
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertEqual(state.resume.reason, "tenant storage quota exceeded")
        self.assertGreater(state.step, 0)           # it had got somewhere, and can go on
        self.tenants.put(Tenant("acme", max_state_bytes=None))
        self.store.release("acme-0")
        deps = self.deps()
        self.run_workers(deps)
        self.assertEqual(load(self.store, "acme-0").status, RunStatus.COMPLETED)

    def test_a_worker_that_is_stopped_gives_its_run_back(self):
        self.create(1)
        deps = self.deps()
        stepped = threading.Event()
        advance = self.agent.kernel.__class__.advance

        def slow_advance(kernel, ctx):
            out = advance(kernel, ctx)
            stepped.set()
            time.sleep(0.05)
            return out
        self.agent.kernel.__class__.advance = slow_advance
        try:
            t = threading.Thread(target=worker_loop,
                                 args=(WorkerConfig("w0", idle_poll_s=0.01), deps))
            t.start()
            stepped.wait(5)
            deps.shutdown.set()                     # a deploy
            t.join(timeout=10)
        finally:
            self.agent.kernel.__class__.advance = advance
        row = self.store.row("acme-0")
        self.assertEqual((row["status"], row["worker_id"], row["reclaims"]),
                         ("suspended", None, 0))
        self.assertEqual(self.store.claim_next("w1", 60), "acme-0")     # at once, not in 60 s


class NobodyHoldsARunThatIsNotRunning(unittest.TestCase):
    """The row says who holds a run only while somebody does. A commit that
    suspends or ends a run gives the worker's name back with it."""

    def test_a_finished_run_and_a_waiting_run_name_no_worker(self):
        import fakes
        from durable import Deps, Gateway, SimplePolicy, work
        from policies import from_transcript
        from support_desk import GOAL, World, make_tools, refund_agent
        from durable import Effect
        for approval in (False, True):
            model.clear_routes()
            store = SqliteStateStore()
            tools = make_tools(World())
            if approval:
                tools.effects["create_refund"] = Effect(Effect.DESTRUCTIVE, idempotent_with_key=True,
                                                        requires_approval=True)
            fakes.use(fakes.PolicyTransport(from_transcript(refund_agent)))
            deps = Deps(store=store, tools=tools, gateway=Gateway("fake"),
                        policy=SimplePolicy(tools, on_decision=store.fire))
            store.create(RunState.new("r", goal=GOAL, principal="support"))
            state = work(deps, "w1", "r")
            row = store.row("r")
            self.assertEqual(row["status"], "suspended" if approval else "completed")
            self.assertIsNone(row["worker_id"], state.status)


class Heartbeats(unittest.TestCase):
    def test_a_slow_transition_keeps_its_lease_only_with_a_heartbeat(self):
        for beat in (False, True):
            store = SqliteStateStore(install_blobs=False)
            store.create(RunState.new("r", goal="g", principal="p"))
            store.claim_next("w1", ttl_s=0.3)
            if beat:
                with Heartbeat(store, "r", "w1", lease_s=0.3) as hb:
                    time.sleep(0.8)                 # one model call, longer than the lease
                self.assertFalse(hb.lost)
            else:
                time.sleep(0.8)
            stolen = store.claim_next("w2", ttl_s=0.3)
            self.assertEqual(stolen, None if beat else "r", f"heartbeat={beat}")

    def test_a_heartbeat_notices_that_the_run_is_gone(self):
        store = SqliteStateStore(install_blobs=False)
        store.create(RunState.new("r", goal="g", principal="p"))
        store.claim_next("w1", ttl_s=0.15)
        with Heartbeat(store, "r", "w1", lease_s=0.15) as hb:
            store.db.execute("UPDATE runs SET worker_id='w2' WHERE run_id='r'")
            time.sleep(0.2)
        self.assertTrue(hb.lost)


if __name__ == "__main__":
    unittest.main()
