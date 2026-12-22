"""Chapter 40, on disk: a graph run through crashes, restarts, a person's
decision and a child run. The far side is the judge throughout."""
import dataclasses
import json
import threading
import time
import unittest

from tests import _path  # noqa: F401
import model
import fakes
import durable
import graphrun
from durable import (Config, Deps, Gateway, RunStatus, SimplePolicy, ConcurrentModification,
                     kill_at, load)
from graph import GraphConfig, GraphState, WorkerPool, restart
from graphrun import (DelegatingPolicy, GraphRunDeps, GraphStore, Runtime, children_key,
                      graph_work)
from store import SqliteStateStore
from taskgraph import Node
from policies import from_transcript
import migration
import repair
import triage
from migration import World, make_plane, planned

RID = "mig"


def setup(world=None, verify_disable=True, workers=8, **cfg):
    """workers=1 makes the tick on which each node starts the same in every
    run, for the tests that have to crash on one particular tick."""
    g, world, _ = planned(world=world)
    plane = make_plane(world, verify_disable=verify_disable)
    store = SqliteStateStore()
    deps = GraphRunDeps(store=store, tools=plane, policy=SimplePolicy(plane),
                        pool=WorkerPool(workers),
                        cfg=GraphConfig(max_parallel_per_run=workers, **cfg))
    deps.gstore.create(RID, g, principal="ops")
    return g, world, deps


def crash_then_resume(deps, point, tick, rid=RID):
    """Kill the worker at a boundary. What it had started still lands on
    the far side; the lease runs out; a second worker takes over."""
    with kill_at(point, tick):
        done = graph_work(deps, "w1", rid)
        if done is not None:
            return done, False                      # the boundary was never reached
    deps.pool.close(wait=True)
    deps.store.expire_leases()
    deps.pool = WorkerPool(8)
    # None: the dead worker's last commit had already finished the run.
    return graph_work(deps, "w2", rid) or load(deps.store, rid), True


def migrated_once(test, world):
    test.assertEqual(world.v3, world.v2)
    test.assertFalse(world.v2_enabled)
    test.assertEqual(world.effects["snapshot_tables"], 1)
    test.assertEqual(world.effects["disable_endpoints"], 1)
    test.assertEqual([world.effects[f"convert_batch({i})"] for i in range(8)], [1] * 8)


class OnDisk(unittest.TestCase):
    def test_a_clean_run(self):
        g, world, deps = setup()
        state = graph_work(deps, "w1", RID)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        migrated_once(self, world)
        rows = dict(deps.store.db.execute(
            "SELECT status, COUNT(*) FROM graph_nodes WHERE run_id=? GROUP BY status", (RID,)))
        self.assertEqual(rows, {"done": 39})
        kinds = [e.kind for e in deps.store.events(RID)]
        self.assertEqual(kinds[:3], ["created", "graph_created", "claimed"])
        self.assertEqual(kinds.count("node_started"), 29)
        self.assertEqual(kinds.count("node_finished"), 29)
        self.assertEqual(kinds[-1], "graph_settled")
        self.assertEqual(load(deps.store, RID).status, RunStatus.COMPLETED)

    def test_the_tables_and_the_log_rebuild_the_live_state(self):
        g, world, deps = setup()
        graph_work(deps, "w1", RID)
        g2, gs2 = deps.gstore.load(RID)
        self.assertEqual(g2.nodes, g.nodes)
        self.assertEqual(gs2.done, set(g.nodes))
        self.assertEqual(set(gs2.artifacts), {a.name for n in g.primitives() for a in n.produces})
        self.assertAlmostEqual(gs2.spent_usd, 1.48)
        self.assertEqual(set(gs2.keys), {n.id for n in g.primitives()})   # stored when run

    def test_in_flight_is_on_disk_before_anything_starts(self):
        g, world, deps = setup()
        with kill_at("after_graph_commit_before_start", 0):
            graph_work(deps, "w1", RID)
        self.assertEqual(world.calls, [])                       # nothing touched the world
        flying = [r[0] for r in deps.store.db.execute(
            "SELECT node_id FROM graph_nodes WHERE run_id=? AND status='in_flight'", (RID,))]
        self.assertEqual(len(flying), 2)                        # snapshot and partition

    def test_every_boundary_of_every_tick(self):
        """Kill at each of the three boundaries of each tick of a run. The
        resumed run completes, and the far side saw each effect once."""
        reached = 0
        for point in graphrun.KILL_POINTS:
            for tick in range(0, 40):
                g, world, deps = setup()
                state, crashed = crash_then_resume(deps, point, tick)
                with self.subTest(point=point, tick=tick):
                    self.assertEqual(state.status, RunStatus.COMPLETED, state.note)
                    migrated_once(self, world)
                if not crashed:
                    break
                reached += 1
        self.assertGreaterEqual(reached, 24)

    def test_crash_twice(self):
        g, world, deps = setup()
        with kill_at("after_start", 3):
            graph_work(deps, "w1", RID)
        deps.pool.close(wait=True)
        deps.store.expire_leases()
        deps.pool = WorkerPool(8)
        state, _ = crash_then_resume(deps, "after_graph_commit_before_start", 2)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        migrated_once(self, world)
        self.assertGreaterEqual(load(deps.store, RID).reclaims, 2)

    def test_a_stale_worker_is_refused_by_the_fence(self):
        g, world, deps = setup()
        store, gstore = deps.store, deps.gstore
        rid = store.claim_next("w1", ttl_s=30)
        stale_state, stale_lease = load(store, rid), store.lease_for(rid, "w1")
        g1, gs1 = gstore.load(rid)
        store.expire_leases()
        self.assertEqual(graph_work(deps, "w2", RID).status, RunStatus.COMPLETED)
        gs1.done.add("n1")
        with self.assertRaises(ConcurrentModification):
            gstore.commit(stale_state, stale_lease, [("node_finished", {"node": "n1"})],
                          g1, gs1, {}, status=RunStatus.RUNNING)
        migrated_once(self, world)


class AskThePersonWhenNothingElseCan(unittest.TestCase):
    def crash_around_disable(self, point):
        """Find the tick that starts disable_endpoints and die there."""
        for tick in range(5, 60):
            g, world, deps = setup(verify_disable=False, workers=1)
            with kill_at(point, tick):
                graph_work(deps, "w1", RID)
            deps.pool.close(wait=True)
            flying = {r[0] for r in deps.store.db.execute(
                "SELECT node_id FROM graph_nodes WHERE run_id=? AND status='in_flight'", (RID,))}
            disable = g.resolve("disable v2 endpoints")
            if disable in flying:
                deps.store.expire_leases()
                deps.pool = WorkerPool(8)
                return g, world, deps, disable
        self.fail("never caught disable_endpoints in flight")

    def test_an_unverifiable_effect_suspends_the_run(self):
        for point, happened in [("after_graph_commit_before_start", False),
                                ("after_start", True)]:
            with self.subTest(point=point):
                g, world, deps, disable = self.crash_around_disable(point)
                self.assertEqual(world.v2_enabled, not happened)
                state = graph_work(deps, "w2", RID)
                self.assertEqual(state.status, RunStatus.SUSPENDED)
                self.assertEqual(state.resume.kind, "human")
                self.assertIn("cannot verify", state.resume.reason)
                self.assertIsNone(graph_work(deps, "w3", RID))      # not claimable

                # A person looks at the far side and says what they found.
                deps.gstore.settle(RID, disable, happened=not world.v2_enabled)
                state = graph_work(deps, "w3", RID)
                self.assertEqual(state.status, RunStatus.COMPLETED, state.note)
                migrated_once(self, world)


class LoopsOnDisk(unittest.TestCase):
    def setup(self, failing):
        repo = repair.Repo(failing=failing)
        g = repair.repair_graph()
        p = repair.plane(repo)
        deps = GraphRunDeps(store=SqliteStateStore(), tools=p, policy=SimplePolicy(p),
                            pool=WorkerPool(4), cfg=GraphConfig())
        deps.gstore.create("fix", g, principal="dev")
        return repo, g, deps

    def test_a_loop_survives_a_crash_in_any_tick(self):
        for point in graphrun.KILL_POINTS:
            for tick in range(0, 30):
                repo, g, deps = self.setup((7, 4, 2, 0))
                state, crashed = crash_then_resume(deps, point, tick, rid="fix")
                with self.subTest(point=point, tick=tick):
                    self.assertEqual(state.status, RunStatus.COMPLETED, state.note)
                    self.assertEqual(repo.effects, {"write_patch": 4, "open_pr": 1})
                    self.assertEqual(repo.prs, ["patch_4"])
                    _, gs = deps.gstore.load("fix")
                    self.assertEqual(gs.loop_state["green"].iterations, 4)
                if not crashed:
                    break

    def test_a_loop_without_a_termination_argument_is_not_accepted(self):
        repo, g, deps = self.setup((0,))
        g.loops["green"] = dataclasses.replace(g.loops["green"], terminates_because="")
        with self.assertRaises(ValueError) as caught:
            deps.gstore.create("fix2", g, principal="dev")
        self.assertIn("no termination argument", str(caught.exception))

    def test_a_stopped_loop_fails_the_run_and_says_why(self):
        repo, g, deps = self.setup((7, 4, 4, 4))
        state = graph_work(deps, "w1", "fix")
        self.assertEqual(state.status, RunStatus.FAILED)
        self.assertEqual(state.note, "green: green: no progress in 2 iterations")
        self.assertEqual(repo.prs, [])

    def test_an_oscillating_measure_is_not_progress(self):
        repo, g, deps = self.setup((3, 2, 3, 2, 3, 2, 3, 2))
        state = graph_work(deps, "w1", "fix")
        self.assertEqual(state.status, RunStatus.FAILED)
        self.assertIn("no progress", state.note)
        self.assertEqual(len(repo.patches), 4)      # 3, 2, then two that did not beat 2


class Restart(unittest.TestCase):
    def setUp(self):
        self.store = SqliteStateStore()
        self.n = 0

    def run_graph(self, g, desk, **cfg):
        self.n += 1
        p = triage.plane(desk)
        deps = GraphRunDeps(store=self.store, tools=p, policy=SimplePolicy(p),
                            pool=WorkerPool(4), cfg=GraphConfig(**cfg.pop("cfg", {})), **cfg)
        rid = deps.gstore.create(f"triage-{self.n}", g, principal="support")
        return graph_work(deps, "w", rid), deps, rid

    def first(self):
        g = triage.triage_graph()
        desk = triage.Desk()
        state, _, _ = self.run_graph(g, desk)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(sum(desk.executed.values()), 14)
        return g

    def test_an_edited_prompt_reruns_that_node_and_the_effect_that_publishes_it(self):
        g, desk = self.first(), triage.Desk()
        state, _, _ = self.run_graph(
            restart(g, {"summarise": {"prompt": "Summarise for the customer."}}), desk)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(desk.executed, {"summarise": 1, "post_note": 1})
        self.assertEqual(len(desk.notes), 1)

    def test_without_the_index_everything_runs_again(self):
        g, desk = self.first(), triage.Desk()
        state, _, _ = self.run_graph(restart(g, {}), desk, reuse=False)
        self.assertEqual(sum(desk.executed.values()), 14)

    def test_the_key_is_over_input_content_not_input_names(self):
        g = self.first()
        # A query that differs only in case and spacing: search_kb runs
        # again and returns the same bytes, so nothing below it moves.
        desk = triage.Desk()
        state, deps, rid = self.run_graph(
            restart(g, {"search_kb": {"query": " Billing Address NULL"}}), desk)
        self.assertEqual(desk.executed, {"search_kb": 1})
        # A different query: its consumers run, and theirs. The rest do not.
        desk = triage.Desk()
        self.run_graph(restart(g, {"search_kb": {"query": "shipping address"}}), desk,
                       cfg={"repeat_effects": True})
        self.assertEqual(set(desk.executed), {"search_kb", "rerank", "diagnose", "steps",
                                              "risk", "summarise", "post_note"})

    def test_a_new_tool_version_invalidates_that_tools_work(self):
        g, desk = self.first(), triage.Desk()
        desk.versions["rerank"] = "2"
        self.run_graph(restart(g, {}), desk, cfg={"repeat_effects": True})
        self.assertEqual(desk.executed, {"rerank": 1, "post_note": 1})

    def test_an_identical_effect_is_asked_about_not_repeated(self):
        g, desk = self.first(), triage.Desk()
        state, deps, rid = self.run_graph(restart(g, {}), desk)
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertEqual(desk.executed, {})                     # thirteen reused, one held
        self.assertIn("triage-1 already did this with the same inputs", state.resume.reason)
        # "Yes, post it again."
        deps.gstore.settle(rid, "post", happened=False)
        state = graph_work(deps, "w", rid)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(desk.executed, {"post_note": 1})

    def test_or_the_person_says_it_stands(self):
        g, desk = self.first(), triage.Desk()
        state, deps, rid = self.run_graph(restart(g, {}), desk)
        deps.gstore.settle(rid, "post", happened=True, artifacts={"note": {"note_id": 1}})
        state = graph_work(deps, "w", rid)
        self.assertEqual(state.status, RunStatus.COMPLETED)
        self.assertEqual(desk.executed, {})

    def test_the_key_is_on_the_node_record(self):
        g = self.first()
        keys = dict(self.store.db.execute(
            "SELECT node_id, content_key FROM graph_nodes WHERE run_id='triage-1'"))
        self.assertEqual(len([k for k in keys.values() if k]), 14)
        self.assertIsNone(keys["triage"])                       # a compound has no work


def child_brain(messages):
    """The child agent: read the totals, then report."""
    steps = len([m for m in messages if m["role"] == "assistant"])
    if steps == 0:
        return fakes.response(calls=[("reconcile_totals", {}), ("disable_endpoints",
                                                                {"version": "v2"})])
    tool = [m["content"] for m in messages if m["role"] == "tool"]
    return fakes.response(content=json.dumps({"report": f"difference: {tool[0]}",
                                              "second_call": tool[1][:40]}))


def with_report_child(brain=child_brain, workers=8):
    """The migration, plus a last node that is a whole agent run."""
    g, world, plane = planned()
    g.add(Node("report", g.root, "primitive", "write the migration report",
               tool="subagent", args={"tools": ["reconcile_totals", "count_rows"],
                                      "budget_share": 0.25},
               depends_on=[g.resolve("disable v2 endpoints")],
               produces=[{"name": "report", "kind": "value", "schema": {"type": "string"}}],
               done_when={"kind": "artifact_valid"}))
    store = SqliteStateStore()
    gstore = GraphStore(store)
    policy = SimplePolicy(plane, limits={"steps": 40})
    fakes.use(fakes.PolicyTransport(from_transcript(brain)), prefix="fake-child")
    agents = Deps(store=store, tools=plane, gateway=Gateway("fake-child"),
                  policy=DelegatingPolicy(policy, gstore), cfg=Config())
    runtime = Runtime(gstore, agents)
    deps = GraphRunDeps(store=store, tools=plane, policy=policy, pool=WorkerPool(workers),
                        cfg=GraphConfig(max_parallel_per_run=workers), gstore=gstore,
                        runtime=runtime)
    gstore.create(RID, g, principal="ops")
    return g, world, deps, runtime



class Children(unittest.TestCase):
    def test_the_parent_suspends_and_the_child_wakes_it(self):
        g, world, deps, runtime = with_report_child()
        state = graph_work(deps, "w1", RID)
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertEqual(state.resume.key, children_key(RID))
        self.assertIsNone(graph_work(deps, "w1", RID))          # nothing to claim: no worker held
        child_id = f"{RID}.report.0.0"
        self.assertEqual(runtime.get(child_id).status, RunStatus.CREATED)

        self.assertEqual(runtime.pump(), 1)
        child = runtime.get(child_id)
        self.assertTrue(child.completed)
        self.assertEqual(deps.store.row(RID)["priority"], graphrun.PARENT_WAKE_PRIORITY)

        state = graph_work(deps, "w1", RID)
        self.assertEqual(state.status, RunStatus.COMPLETED, state.note)
        _, gs = deps.gstore.load(RID)
        report = json.loads(deps.store.blobs.get(gs.artifacts["report"].sha256))
        self.assertEqual(report, 'difference: {"difference_cents": 0}')

    def test_the_child_has_what_was_delegated_and_no_more(self):
        g, world, deps, runtime = with_report_child()
        graph_work(deps, "w1", RID)
        self.assertEqual(world.effects["disable_endpoints"], 1)     # the parent's own node
        runtime.pump()
        child = runtime.get(f"{RID}.report.0.0")
        self.assertIn("disable_endpoints is not available",
                      json.loads(child.answer)["second_call"])
        self.assertEqual(world.effects["disable_endpoints"], 1)     # the child's call did nothing
        cap = DelegatingPolicy(deps.policy, deps.gstore).mint("ops", f"{RID}.report.0.0",
                                                               ttl_s=30)
        self.assertEqual(cap.tools, {"reconcile_totals", "count_rows"})
        self.assertEqual(cap.limits["steps"], 10)                   # a quarter of the parent's

    def test_a_child_that_does_not_hand_back_what_was_declared_fails_the_node(self):
        g, world, deps, runtime = with_report_child(
            brain=lambda m: fakes.response(content=json.dumps({"report": 42})))
        state = graph_work(deps, "w1", RID)
        while state.status is RunStatus.SUSPENDED:      # each retry is a new child
            self.assertEqual(runtime.pump(), 1)
            state = graph_work(deps, "w1", RID)
        self.assertEqual(state.status, RunStatus.FAILED)
        self.assertIn("artifact report does not match its schema", state.note)
        self.assertEqual(deps.store.db.execute("SELECT COUNT(*) FROM run_parents").fetchone()[0],
                         g.nodes["report"].max_attempts)

    def test_a_crash_between_recording_the_child_and_creating_it(self):
        for tick in range(5, 60):                   # find the tick that starts the child
            g, world, deps, runtime = with_report_child(workers=1)
            crashed = True
            with kill_at("after_graph_commit_before_start", tick):
                graph_work(deps, "w1", RID)
                crashed = False                     # it returned: no boundary was hit
            row = deps.store.db.execute(
                "SELECT child_run_id FROM graph_nodes WHERE run_id=? AND node_id='report' "
                "AND status='in_flight'", (RID,)).fetchone()
            if row and crashed and not deps.gstore.exists(row[0]):
                break
        else:
            self.fail("never crashed on the tick that starts the child")
        self.assertEqual(row[0], f"{RID}.report.0.0")               # named, and...
        self.assertFalse(deps.gstore.exists(row[0]))                # ...not yet created
        deps.pool.close(wait=True)
        deps.store.expire_leases()
        deps.pool = WorkerPool(8)
        self.assertEqual(graph_work(deps, "w2", RID).status, RunStatus.SUSPENDED)
        self.assertTrue(deps.gstore.exists(row[0]))                 # reconcile created it
        runtime.pump()
        self.assertEqual(graph_work(deps, "w2", RID).status, RunStatus.COMPLETED)
        self.assertEqual(deps.store.db.execute(
            "SELECT COUNT(*) FROM run_parents").fetchone()[0], 1)   # one child, not two


class CancellingAGraph(unittest.TestCase):
    """Section 41.4's three tiers, for nodes, and section 18.3's promise
    that cancelling a parent cancels what it spawned."""

    def run_in_thread(self, deps, out):
        t = threading.Thread(target=lambda: out.update(state=graph_work(deps, "w1", RID)))
        t.start()
        return t

    def test_an_effect_in_flight_is_recorded_and_nothing_new_starts(self):
        g, world, deps = setup(world=World(delay=0.15), workers=8)
        out = {}
        worker = self.run_in_thread(deps, out)
        while "convert_batch(0)" not in world.calls and worker.is_alive():
            time.sleep(0.005)                       # a conversion is now on the wire
        self.assertEqual(deps.gstore.request_cancel(RID, "wrong cutover window"),
                         {RID: "running"})
        worker.join(timeout=10)
        state = out["state"]
        self.assertEqual(state.status, RunStatus.CANCELLED)
        self.assertEqual(state.note, "wrong cutover window")
        g2, gs = deps.gstore.load(RID)
        self.assertEqual(gs.in_flight, set())
        converted = sorted(k for k in world.effects if k.startswith("convert"))
        self.assertTrue(converted)
        # Every conversion the far side saw is recorded as done: none was
        # abandoned half-known.
        done = {g2.nodes[i].args.get("batch") for i in gs.done
                if g2.nodes[i].tool == "convert_batch"}
        self.assertEqual(sorted(f"convert_batch({b})" for b in done), converted)
        self.assertTrue(world.v2_enabled)           # the plan went no further
        self.assertNotIn("reconcile_totals", world.calls)
        self.assertIsNone(graph_work(deps, "w2", RID))

    def test_cancelling_a_parent_cancels_its_child(self):
        g, world, deps, runtime = with_report_child()
        self.assertEqual(graph_work(deps, "w1", RID).status, RunStatus.SUSPENDED)
        child = f"{RID}.report.0.0"
        left = deps.gstore.request_cancel(RID, "no longer needed")
        self.assertEqual(left, {RID: "cancelled", child: "cancelled"})
        self.assertEqual(load(deps.store, child).note,
                         f"parent {RID} was cancelled: no longer needed")
        self.assertEqual(runtime.pump(), 0)         # the child will never run
        self.assertIsNone(graph_work(deps, "w1", RID))

    def test_a_child_that_is_running_stops_at_its_next_boundary(self):
        g, world, deps, runtime = with_report_child()
        graph_work(deps, "w1", RID)
        child = f"{RID}.report.0.0"
        deps.store.claim_next("child-worker", ttl_s=30, run_id=child)   # a worker holds it
        left = deps.gstore.request_cancel(RID, "no longer needed")
        self.assertEqual(left[child], "running")
        deps.store.expire_leases()
        state = durable.work(runtime.agent_deps, "child-worker-2", run_id=child)
        self.assertEqual(state.status, RunStatus.CANCELLED)


if __name__ == "__main__":
    unittest.main()
