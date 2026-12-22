"""Chapter 39: the durable kernel. Every claim the chapter makes about
resumption is a test here."""
import json
import unittest
from collections import Counter
from unittest import mock

from tests import _path  # noqa: F401
from tests._path import COMPANION
import model
import fakes
import machine
import durable
from durable import (Config, Deps, Event, Fact, Gateway, KILL_POINTS, RunState, RunStatus,
                     SimplePolicy, SimulatedCrash, UnmigratableRun, kill_at, load, migrate,
                     rebuild_messages, reconcile_world, resume, still_wanted, work,
                     ConcurrentModification, LeaseLost, Effect, Outcome)
from machine import S, RateLimited
from store import SqliteStateStore
from crashtest import (Task, RUN_ID, run_to_completion, run_until_killed, resume_to_completion,
                       effect_multiset, no_effect_recorded_twice, count_boundaries,
                       run_with_crashes,
                       test_resumption_at_every_boundary as resumption_at_every_boundary)
from support_desk import World, make_tools, refund_agent, GOAL
from policies import from_transcript


def refund_task(**kw) -> Task:
    purge = kw.pop("purge", False)
    safe = kw.pop("purge_declared_safe", False)
    return Task(goal=GOAL, policy=from_transcript(lambda m: refund_agent(m, purge=purge)),
                make_world=World, make_tools=lambda w: make_tools(w, purge_declared_safe=safe),
                **kw)


def applied(world) -> Counter:
    return Counter(tool for tool, _ in world.applied)


class CleanRun(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_completes_with_each_effect_once(self):
        task, store = refund_task(), SqliteStateStore()
        done = run_to_completion(task, store)
        self.assertEqual(done.status, RunStatus.COMPLETED)
        self.assertEqual(done.answer, "Refunded ord_1001 in full and emailed the customer.")
        self.assertEqual(applied(done.world), {"create_refund": 1, "send_email": 1, "add_note": 1})
        self.assertEqual(sorted(r.tool for r in done.effects),
                         ["add_note", "create_refund", "send_email"])    # reads are not ledgered
        self.assertTrue(all(r.status == "ok" for r in done.effects))

    def test_the_transition_function_is_chapter_18s(self):
        self.assertIs(durable.step, machine.step)

    def test_state_and_messages_are_functions_of_the_log(self):
        """After every transition: replaying the log gives the live state,
        and rebuilding the messages gives the live messages."""
        task, store = refund_task(cfg=Config(snapshot_every=3)), SqliteStateStore()
        deps = task.deps(store)
        store.create(RunState.new(RUN_ID, goal=GOAL, principal="support"))
        rid = store.claim_next("w", ttl_s=30)
        ctx = resume(store, rid, "w", deps)
        kernel, n = deps.kernel, 0
        while ctx.state.status is RunStatus.RUNNING:
            ctx = kernel.advance(ctx)
            n += 1
            self.assertEqual(load(store, rid), ctx.state)
            self.assertEqual(rebuild_messages(store.events(rid), ctx.state), ctx.messages)
        self.assertGreaterEqual(n, 7)
        # Snapshots are a cache: throw them away and nothing changes (39.6, rule 3).
        with_snapshots = load(store, rid)
        self.assertGreater(with_snapshots.snapshot_seq, 0)
        store.drop_snapshots()
        without = load(store, rid)
        without.snapshot_seq = with_snapshots.snapshot_seq
        self.assertEqual(without, with_snapshots)

    def test_observations_are_stored_by_reference(self):
        task, store = refund_task(), SqliteStateStore()
        run_to_completion(task, store)
        kinds = Counter(e.kind for e in store.events(RUN_ID))
        self.assertEqual(kinds["tool_result"], 4)
        for e in store.events(RUN_ID):
            if e.kind == "tool_result":
                self.assertEqual(set(e.payload), {"call_id", "tool", "sha256"})

    def test_a_collected_blob_leaves_an_honest_gap(self):
        task, store = refund_task(), SqliteStateStore()
        done = run_to_completion(task, store)
        first = next(e for e in store.events(RUN_ID) if e.kind == "tool_result")
        store.blobs.drop(first.payload["sha256"])
        msgs = rebuild_messages(store.events(RUN_ID), load(store, RUN_ID))
        gap = [m for m in msgs if m.role == "tool" and "no longer available" in m.content]
        self.assertEqual(len(gap), 1)
        self.assertEqual(len([m for m in msgs if m.role == "tool"]), 4)   # not a shorter history


class Resumption(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_resumption_at_every_boundary(self):
        """Section 39.8, as printed."""
        resumption_at_every_boundary(refund_task(), SqliteStateStore)

    def test_the_far_side_agrees(self):
        """The ledger could be wrong in a self-consistent way. Ask the world."""
        task = refund_task()
        for point in KILL_POINTS:
            for step in range(1, 5):
                store = SqliteStateStore()
                with kill_at(point, step):
                    run_until_killed(task, store)
                done = resume_to_completion(task, store)
                self.assertEqual(done.status, RunStatus.COMPLETED, (point, step))
                self.assertEqual(applied(done.world),
                                 {"create_refund": 1, "send_email": 1, "add_note": 1},
                                 (point, step))

    def check(self, task, done, clean, where):
        self.assertEqual(done.status, RunStatus.COMPLETED, where)
        self.assertEqual(done.answer, clean.answer, where)
        self.assertEqual(effect_multiset(done), effect_multiset(clean), where)
        self.assertTrue(no_effect_recorded_twice(done.store, RUN_ID), where)
        self.assertTrue(all(r.status in ("ok", "failed") for r in done.effects), where)

    def test_a_crash_at_every_durable_boundary_of_the_run(self):
        """Stronger than the printed test: it kills at the n-th boundary
        crossed, for every n, so the second call of a batch and the second
        transition of a step are covered too."""
        task = refund_task()
        crossed = count_boundaries(task, SqliteStateStore)
        self.assertGreater(len(crossed), 30)
        self.assertEqual({p for p, _ in crossed}, set(KILL_POINTS))
        clean = run_to_completion(task, SqliteStateStore())
        for n in range(len(crossed)):
            done = run_with_crashes(task, SqliteStateStore(), [n])
            self.check(task, done, clean, (n, crossed[n]))

    def test_crashing_twice(self):
        """The resumed run is killed too. Every pair (first crash anywhere,
        second crash at any of the first dozen boundaries after it)."""
        task = refund_task()
        total = len(count_boundaries(task, SqliteStateStore))
        clean = run_to_completion(task, SqliteStateStore())
        for n in range(total):
            for m in range(12):
                done = run_with_crashes(task, SqliteStateStore(), [n, m])
                self.check(task, done, clean, (n, m))

    def test_what_nothing_can_settle_goes_to_a_person(self):
        """Destructive, no verify, no key, interrupted in the ambiguous
        window: the run parks with the reason, and is not claimable."""
        for point in ("after_intent_before_effect", "after_effect_before_outcome"):
            task, store = refund_task(purge=True), SqliteStateStore()
            crossed = []

            def at_purge(p, step, crossed=crossed):
                crossed.append((p, step))
                # the purge is the third effectful call of step 3
                if crossed.count((point, 3)) == 3 and (p, step) == (point, 3):
                    raise SimulatedCrash(p, step)
            with mock.patch("store.checkpoint_hook", at_purge):
                try:
                    run_until_killed(task, store)
                except SimulatedCrash:
                    pass
            parked = resume_to_completion(task, store)
            self.assertEqual(parked.status, RunStatus.SUSPENDED, point)
            state = load(store, RUN_ID)
            self.assertEqual(state.resume.kind, "human")
            self.assertIn("purge_cache at step 3 may or may not have completed",
                          state.resume.reason)
            self.assertIsNone(store.claim_next("worker-c", ttl_s=30))
            happened = point == "after_effect_before_outcome"
            self.assertEqual(len(parked.world.purges), 1 if happened else 0)

            # A person looks, says what happened, and releases the run.
            rec = next(r for r in store.effects(RUN_ID) if r.status == "intent")
            store.settle_effect(RUN_ID, rec.idempotency_key, "ok" if happened else "failed")
            store.release(RUN_ID)
            done = resume_to_completion(task, store)
            self.assertEqual(done.status, RunStatus.COMPLETED, point)
            self.assertEqual(len(done.world.purges), 1, point)          # exactly once
            self.assertEqual(len(done.world.emails), 1, point)

    def test_declaring_verify_makes_that_branch_unreachable(self):
        task = refund_task(purge=True, purge_declared_safe=True)
        resumption_at_every_boundary(task, SqliteStateStore)

    def test_a_worker_that_lost_its_lease_cannot_write(self):
        task, store = refund_task(), SqliteStateStore()
        deps = task.deps(store)
        store.create(RunState.new(RUN_ID, goal=GOAL, principal="support"))
        a = resume(store, store.claim_next("a", ttl_s=30), "a", deps)
        a = deps.kernel.advance(a)                       # start
        a = deps.kernel.advance(a)                       # completion 1
        store.expire_leases()                            # a is wedged; its lease runs out
        b = resume(store, store.claim_next("b", ttl_s=30), "b", deps)
        b = deps.kernel.advance(b)                       # b does step 1's tools
        with self.assertRaises((ConcurrentModification, LeaseLost)):
            deps.kernel.advance(a)                       # a wakes up and tries
        world = task.world(store)
        while b.state.status is RunStatus.RUNNING:
            b = deps.kernel.advance(b)
        self.assertEqual(applied(world), {"create_refund": 1, "send_email": 1, "add_note": 1})


class Suspension(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def approval_task(self):
        def tools(world):
            plane = make_tools(world)
            plane.effects["create_refund"] = Effect(Effect.DESTRUCTIVE, idempotent_with_key=True,
                                                    requires_approval=True)
            return plane
        return Task(goal=GOAL, policy=from_transcript(refund_agent), make_world=World,
                    make_tools=tools)

    def test_approval_suspends_releases_the_worker_and_resumes(self):
        task, store = self.approval_task(), SqliteStateStore()
        waiting = run_to_completion(task, store)
        self.assertEqual(waiting.status, RunStatus.SUSPENDED)
        self.assertEqual(applied(waiting.world), {})                 # nothing done yet
        self.assertIsNone(store.claim_next("w2", ttl_s=30))          # a row, not a process
        state = load(store, RUN_ID)
        self.assertEqual((state.machine, state.resume.kind), (S.AWAITING_APPROVAL, "approval"))

        deps = task.deps(store)                                      # a new process, days later
        deps.policy.open_approval(state.resume.key, RUN_ID, state.pending_calls)
        deps.policy.decide(state.resume.key, approved=True)          # fires the trigger
        done = None
        for _ in range(5):
            got = work(deps, "w2", RUN_ID)
            if got is None:
                break
            done = got
        self.assertEqual(done.status, RunStatus.COMPLETED)
        self.assertEqual(applied(task.world(store)),
                         {"create_refund": 1, "send_email": 1, "add_note": 1})

    def test_denial_fails_the_run_and_does_nothing(self):
        task, store = self.approval_task(), SqliteStateStore()
        run_to_completion(task, store)
        state, deps = load(store, RUN_ID), task.deps(store)
        deps.policy.open_approval(state.resume.key, RUN_ID, state.pending_calls)
        deps.policy.decide(state.resume.key, approved=False)
        done = work(deps, "w2", RUN_ID)
        self.assertEqual((done.status, done.note), (RunStatus.FAILED, "approval denied"))
        self.assertEqual(applied(task.world(store)), {})

    def test_rate_limit_becomes_a_timer_not_a_sleeping_process(self):
        task, store = refund_task(), SqliteStateStore()
        deps = task.deps(store)
        calls = {"n": 0}
        inner = deps.gateway.complete

        def limited_once(req, cap):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RateLimited(retry_after=45.0)
            return inner(req, cap)
        deps.gateway.complete = limited_once
        store.create(RunState.new(RUN_ID, goal=GOAL, principal="support"))
        state = work(deps, "w", RUN_ID)
        self.assertEqual((state.status, state.machine), (RunStatus.SUSPENDED, S.BACKING_OFF))
        self.assertAlmostEqual(store.row(RUN_ID)["resume_at"] - state.suspended_at, 45.0, places=3)
        self.assertIsNone(work(deps, "w", RUN_ID))                   # not yet
        with mock.patch("durable.time.time", lambda: state.suspended_at + 46):
            done = work(deps, "w", RUN_ID)
        self.assertEqual(done.status, RunStatus.COMPLETED)

    def test_replay_consults_no_configuration(self):
        """A deploy between suspend and resume changes the budget and the
        policy. The state replays to exactly what it was."""
        task, store = self.approval_task(), SqliteStateStore()
        run_to_completion(task, store)
        before = load(store, RUN_ID)
        with mock.patch.object(durable, "ASSEMBLER", None), \
             mock.patch.object(durable.SimplePolicy, "check", side_effect=AssertionError), \
             mock.patch.object(durable, "step", side_effect=AssertionError):
            self.assertEqual(load(store, RUN_ID), before)


class LongPauses(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def paused_ctx(self, hours: float):
        task, store = Suspension().approval_task(), SqliteStateStore()
        run_to_completion(task, store)
        state, deps = load(store, RUN_ID), task.deps(store)
        deps.policy.open_approval(state.resume.key, RUN_ID, state.pending_calls)
        deps.policy.decide(state.resume.key, approved=True)
        later = state.suspended_at + hours * 3600
        return task, store, deps, later

    def test_stale_facts_are_refetched_and_the_agent_is_told(self):
        task, store, deps, later = self.paused_ctx(hours=72)
        deps.tools.refetchers["price"] = lambda fact: 3900
        deps.tools.refetchers["ticket"] = lambda fact: None
        with mock.patch("durable.time.time", lambda: later):
            rid = store.claim_next("w", ttl_s=30)
            state = load(store, rid)
            state.pinned.facts = [Fact("refund amount", "price", 4200),
                                  Fact("ticket T-7", "ticket", "open"),
                                  Fact("policy doc", "document", "v3")]
            with mock.patch("durable.load", lambda s, r: state):
                ctx = resume(store, rid, "w", deps)
        told = ctx.messages[-1]
        self.assertEqual(told.role, "user")
        self.assertIn("paused for 72.0 hours", told.content)
        self.assertIn("refund amount changed from 4200 to 3900", told.content)
        self.assertIn("ticket T-7 no longer exists", told.content)
        self.assertNotIn("policy doc", told.content)                 # unchanged: not mentioned
        self.assertEqual(ctx.trace.notes[0]["what"], "stale_fact_updated")

    def test_what_the_agent_was_told_survives_the_next_resume(self):
        """The note and the corrected facts are an event. A worker that dies
        right after telling the model leaves a successor whose rebuilt
        history has the note in it, once, and the facts as corrected."""
        task, store, deps, later = self.paused_ctx(hours=72)
        deps.tools.refetchers["price"] = lambda fact: 3900
        with mock.patch("durable.time.time", lambda: later):
            rid = store.claim_next("w", ttl_s=30)
            state = load(store, rid)
            state.pinned.facts = [Fact("refund amount", "price", 4200)]
            with mock.patch("durable.load", lambda s, r: state):
                resume(store, rid, "w", deps)
            self.assertEqual(store.events(rid)[-1].kind, "fact_changed")

            store.expire_leases()                                    # the worker dies here
            self.assertEqual(store.claim_next("w2", ttl_s=30), rid)
            again = resume(store, rid, "w2", deps)                   # nothing mocked now
        notes = [m.content for m in again.messages
                 if m.role == "user" and "changed from 4200 to 3900" in (m.content or "")]
        self.assertEqual(len(notes), 1)                              # told, and told once
        self.assertEqual(again.state.pinned.facts[0].value, 3900)
        self.assertEqual(again.state.pinned.changes, [])
        self.assertEqual([e.kind for e in store.events(rid)].count("fact_changed"), 1)

    def test_nothing_is_said_when_nothing_moved(self):
        task, store, deps, later = self.paused_ctx(hours=72)
        deps.tools.refetchers["price"] = lambda fact: fact.value
        with mock.patch("durable.time.time", lambda: later):
            rid = store.claim_next("w", ttl_s=30)
            state = load(store, rid)
            state.pinned.facts = [Fact("refund amount", "price", 4200)]
            with mock.patch("durable.load", lambda s, r: state):
                ctx = resume(store, rid, "w", deps)
        self.assertNotIn("paused for", ctx.messages[-1].content or "")
        self.assertNotIn("fact_changed", [e.kind for e in store.events(rid)])

    def test_a_pause_does_not_spend_the_time_budget(self):
        """Three days waiting for a person is not three days of running."""
        task, store, deps, later = self.paused_ctx(hours=72)
        with mock.patch("durable.time.time", lambda: later):
            done = None
            for _ in range(5):
                got = work(deps, "w", RUN_ID)
                if got is None:
                    break
                done = got
        self.assertEqual((done.status, done.note), (RunStatus.COMPLETED, None))

    def test_still_wanted_asks_the_record_of_record(self):
        task, store, deps, later = self.paused_ctx(hours=30)
        rid = store.claim_next("w", ttl_s=30)
        ctx = resume(store, rid, "w", deps)

        class Sessions:
            def is_active(self, sid): return False

        class Tasks:
            open = True
            def is_still_open(self, tid): return self.open
        deps.sessions, deps.tasks = Sessions(), Tasks()
        with mock.patch("durable.time.time", lambda: ctx.state.suspended_at + 60):
            self.assertTrue(still_wanted(ctx, deps))                 # a short pause
        with mock.patch("durable.time.time", lambda: later):
            self.assertTrue(still_wanted(ctx, deps))
            deps.tasks.open = False
            self.assertFalse(still_wanted(ctx, deps))                # closed while it waited


class Migration(unittest.TestCase):
    def corpus(self):
        return sorted((COMPANION / "fixtures" / "checkpoints").glob("v*.json"))

    def test_every_checkpoint_in_the_corpus_migrates(self):
        self.assertGreaterEqual(len(self.corpus()), 2)
        for path in self.corpus():
            with self.subTest(path.name):
                state = migrate(json.loads(path.read_text()))
                self.assertEqual(state.schema_version, durable.CURRENT_SCHEMA_VERSION)
                self.assertIsInstance(state.machine, S)
                self.assertEqual(state.budget_spent.input_tokens, 18_400)

    def test_a_version_with_no_migration_is_loud(self):
        with self.assertRaises(UnmigratableRun) as cm:
            migrate({"schema_version": 2})
        self.assertEqual(cm.exception.from_version, 2)


if __name__ == "__main__":
    unittest.main()
