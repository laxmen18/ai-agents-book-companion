"""Chapter 40: executing a task graph. Running one node, the ready-set
loop, the tick executor, loops, graphs that grow, and what the far side saw."""
import json
import unittest

from tests import _path  # noqa: F401
import graph
from graph import (ArtifactStore, CheckError, DanglingDependency, Deadlocked, DuplicateNode,
                   GraphConfig, GraphDeps, GraphMutation, GraphState, Loop, LoopGuard,
                   MutationConflict, Outcome, WorkerPool, apply_mutation, bind, dependents,
                   drive, evaluate, execute_dag, graph_from_json, longest_tail,
                   rebuild_graph, run_node, satisfies, validate_loops, validates)
from durable import Effect, Event, idempotency_key
from taskgraph import Criterion, Node, TaskGraph, structural_checks
import migration
import repair
from migration import CONVERT, World, capability, expand_batches, make_plane, planned


def deps_for(world_or_plane, pool: int = 8, **kw) -> GraphDeps:
    plane = make_plane(world_or_plane) if isinstance(world_or_plane, World) else world_or_plane
    return GraphDeps(tools=plane, artifacts=ArtifactStore(), capability=capability(plane),
                     pool=WorkerPool(pool), **kw)


def find(g: TaskGraph, goal: str) -> Node:
    return g.nodes[g.resolve(goal)]


def events(gs, kind):
    return [p for k, p in gs.log if k == kind]


class Expressions(unittest.TestCase):
    def test_what_a_criterion_may_say(self):
        names = {"batches": 8, "test_result": {"failing": 2, "of": 40}, "rows": [1, 2, 3]}
        for expr, want in [("batches == 8", True), ("test_result.failing == 0", False),
                           ("test_result.failing < test_result.of / 2", True),
                           ("len(rows) == 3 and rows[0] == 1", True),
                           ("not (batches > 8) or false", True),
                           ("0 < batches <= 8", True), ("2 in rows", True)]:
            self.assertEqual(bool(evaluate(expr, names)), want, expr)

    def test_what_it_may_not(self):
        names = {"x": {"y": 1}}
        for expr in ["__import__('os').system('true')", "x.__class__", "x.y.bit_length()",
                     "(lambda: 1)()", "[i for i in x]", "open('f')", "missing == 1",
                     "x.z", "x[", "1 if x else 2"]:
            with self.assertRaises(CheckError, msg=expr):
                evaluate(expr, names)

    def test_only_a_tool_check_may_call_a_tool_and_only_a_read_only_one(self):
        world = World()
        world.partition(50)
        d = deps_for(world)
        ok, why = satisfies(Criterion("tool_check", 'endpoint_status("v2").enabled'), {}, d)
        self.assertTrue(ok, why)
        ok, why = satisfies(Criterion("assertion", 'endpoint_status("v2").enabled'), {}, d)
        self.assertFalse(ok)
        self.assertIn("only a tool_check may call tools", why)
        ok, why = satisfies(Criterion("tool_check", 'disable_endpoints("v2")'), {}, d)
        self.assertFalse(ok)
        self.assertIn("a check may not have effects", why)
        self.assertTrue(world.v2_enabled)
        self.assertEqual(world.effects, {})

    def test_artifact_schemas(self):
        self.assertTrue(validates("snap_1", {"type": "string", "pattern": "^snap_"}))
        self.assertFalse(validates("img_1", {"type": "string", "pattern": "^snap_"}))
        self.assertFalse(validates(True, {"type": "integer"}))
        self.assertTrue(validates({"failing": 0}, {"type": "object", "required": ["failing"],
                                                 "properties": {"failing": {"minimum": 0}}}))
        self.assertFalse(validates({"of": 40}, {"type": "object", "required": ["failing"]}))
        self.assertFalse(validates([1, "a"], {"type": "array", "items": {"type": "integer"}}))

    def test_binding(self):
        inputs = {"patch": "patch_3", "test_result": {"failing": 2}, "nothing": None}
        self.assertEqual(bind({"p": "${patch}", "n": "${test_result.failing}",
                               "msg": "apply ${patch} now", "fb": "${nothing?}",
                               "deep": ["${test_result}"]}, inputs),
                         {"p": "patch_3", "n": 2, "msg": "apply patch_3 now", "fb": None,
                          "deep": [{"failing": 2}]})
        with self.assertRaises(KeyError):
            bind({"p": "${undeclared}"}, inputs)


class OneNode(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.world.partition(50)
        self.d = deps_for(self.world)
        self.gs = GraphState("run")

    def node(self, **kw) -> Node:
        return Node(**{"id": "n", "parent": None, "kind": "primitive", "goal": "g", **kw})

    def test_a_declared_artifact_is_stored_by_reference(self):
        out = run_node(self.node(tool="snapshot_tables", args={"tables": ["billing_v2"]},
                                 produces=[{"name": "snapshot_id", "kind": "value",
                                            "schema": {"type": "string", "pattern": "^snap_"}}],
                                 done_when={"kind": "artifact_valid"}, est_cost_usd=0.02),
                       self.gs, self.d)
        self.assertEqual(out.status, "done")
        ref = out.artifacts["snapshot_id"]
        self.assertEqual(self.d.artifacts.fetch(ref), "snap_0001")
        self.assertEqual(len(ref.sha256), 64)
        self.assertEqual(out.cost_usd, 0.02)        # unmetered: charged at the estimate

    def test_an_artifact_of_the_wrong_shape_fails_the_node(self):
        out = run_node(self.node(tool="snapshot_tables", args={"tables": []},
                                 produces=[{"name": "snapshot_id", "kind": "value",
                                            "schema": {"type": "integer"}}]), self.gs, self.d)
        self.assertTrue(out.failed)
        self.assertIn("does not match its schema", out.error)

    def test_the_executor_checks_the_criterion_not_the_tool(self):
        out = run_node(self.node(tool="count_rows", args={},
                                 produces=[{"name": "converted_rows", "kind": "value"}],
                                 done_when={"kind": "assertion", "expr": "converted_rows == 400"}),
                       self.gs, self.d)
        self.assertTrue(out.failed)                 # the tool succeeded; nothing is converted
        self.assertIn("converted_rows == 400", out.error)

    def test_a_tool_error_is_a_failed_node(self):
        out = run_node(self.node(tool="convert_batch", args={"batch": 0}), self.gs, self.d)
        self.assertTrue(out.failed)
        self.assertIn("was not validated", out.error)

    def test_a_write_carries_a_key_that_is_stable_across_retries_and_new_each_round(self):
        self.world.validate_batch(0) if self.world.snapshot else None
        self.world.snapshot = "snap_0001"
        self.world.validate_batch(0)
        n = self.node(tool="convert_batch", args={"batch": 0})
        for _ in range(3):                           # the same round, three attempts
            self.assertEqual(run_node(n, self.gs, self.d).status, "done")
        self.assertEqual(self.world.effects["convert_batch(0)"], 1)
        self.gs.rounds["n"] = 1                      # a loop's next pass is new work
        run_node(n, self.gs, self.d)
        self.assertEqual(self.world.effects["convert_batch(0)"], 2)


class ReadySetLoop(unittest.TestCase):
    def test_the_migration_runs_in_parallel_and_in_order(self):
        g, world, plane = planned(world=World(delay=0.01))
        gs = execute_dag(g, "run", deps_for(plane), max_parallel=4)
        self.assertEqual(len(gs.done), 29)
        self.assertEqual(world.v3, world.v2)
        self.assertFalse(world.v2_enabled)
        self.assertLessEqual(world.peak, 4)
        self.assertGreater(world.peak, 1)
        # Every write happened exactly once on the far side.
        self.assertEqual(set(world.effects.values()), {1})
        self.assertEqual(len(world.effects), 1 + 8 + 1)

    def test_a_failure_is_reported_as_what_it_blocks(self):
        g, world, plane = planned()
        world.fail["convert_batch(3)"] = 1
        with self.assertRaises(Deadlocked) as caught:
            execute_dag(g, "run", deps_for(plane))
        self.assertIn("blocked on failed nodes", str(caught.exception))
        self.assertTrue(world.v2_enabled)            # nothing past the failure ran

    def test_what_waits_for_a_node(self):
        g, *_ = planned()
        waits = {g.nodes[i].goal for i in dependents(g, g.resolve("convert batch 3"))}
        self.assertIn("verify batch 3", waits)
        self.assertIn("count the converted rows", waits)
        self.assertIn("disable v2 endpoints", waits)
        self.assertNotIn("convert batch 4", waits)
        self.assertNotIn("migrate batch 3", waits)   # its own parent is not "after" it


class Ticks(unittest.TestCase):
    def test_a_clean_run_closes_every_compound(self):
        g, world, plane = planned(world=World(delay=0.005))
        gs = drive(g, deps_for(plane), GraphConfig(max_parallel_per_run=3))
        self.assertEqual(gs.stopped, "")
        self.assertEqual(len(gs.done), len(g.nodes))            # leaves AND compounds
        self.assertLessEqual(world.peak, 3)
        verdicts = {e["node"]: e["verdict"] for e in events(gs, "boundary")}
        self.assertEqual(set(verdicts.values()), {"exit"})
        self.assertEqual(len(verdicts), 10)
        self.assertAlmostEqual(gs.spent_usd, 1.48)

    def test_retry_is_in_place(self):
        g, world, plane = planned()
        world.fail["verify_batch(5)"] = 2
        gs = drive(g, deps_for(plane))
        self.assertEqual(len(gs.done), len(g.nodes))
        # Two failures and a success, then the leaf's own tool_check, then
        # its parent's: the criterion is evaluated by the executor each time.
        self.assertEqual(world.calls.count("verify_batch(5)"), 3 + 1 + 1)
        self.assertEqual(world.effects["convert_batch(5)"], 1)
        self.assertEqual(gs.attempts, {})                                # cleared on success

    def test_a_node_that_fails_for_good_takes_only_its_dependents(self):
        g, world, plane = planned()
        world.fail["validate_batch(2)"] = 99
        gs = drive(g, deps_for(plane))
        bad = g.resolve("validate batch 2")
        self.assertEqual(gs.failed, {bad})
        self.assertEqual(gs.attempts[bad], g.nodes[bad].max_attempts)
        skipped = {g.nodes[i].goal for i in gs.skipped}
        self.assertEqual(skipped, {"convert batch 2", "verify batch 2", "count the converted rows",
                                   "reconcile totals between v2 and v3", "disable v2 endpoints"})
        self.assertEqual(len(world.v3), 350)         # the other seven batches finished
        self.assertTrue(world.v2_enabled)
        self.assertTrue(gs.finished(g))
        self.assertNotIn(g.root, gs.done)

    def test_a_compound_has_to_meet_its_own_criterion(self):
        g, world, plane = planned()
        convert = find(g, CONVERT)
        convert.done_when = Criterion("assertion", "converted_rows >= 401")
        gs = drive(g, deps_for(plane))
        self.assertEqual(gs.failed, {convert.id})
        self.assertIn("converted_rows >= 401", gs.errors[convert.id])
        self.assertTrue(world.v2_enabled)            # reconcile and disable never ran
        self.assertNotIn("reconcile_totals", world.calls)

    def test_admission_is_bounded_by_what_is_left_to_spend(self):
        g, world, plane = planned()
        gs = drive(g, deps_for(plane), GraphConfig(max_parallel_per_run=8, budget_usd=0.50))
        self.assertTrue(gs.stopped.startswith("budget:"), gs.stopped)
        self.assertLessEqual(gs.spent_usd, 0.50 + 1e-9)
        self.assertTrue(world.v2_enabled)

    def test_the_critical_path_goes_first(self):
        g = graph_from_json({"root": "r", "nodes": [
            {"id": "r", "kind": "compound", "goal": "r"},
            {"id": "quick", "parent": "r", "kind": "primitive", "goal": "q", "tool": "t"},
            {"id": "head", "parent": "r", "kind": "primitive", "goal": "h", "tool": "t"},
            {"id": "long", "parent": "r", "kind": "primitive", "goal": "l", "tool": "t",
             "depends_on": ["head"], "est_steps": 9}]})
        tail = longest_tail(g)
        self.assertEqual((tail["quick"], tail["head"], tail["long"]), (1, 10, 9))

    def test_a_result_for_a_node_no_longer_in_flight_is_dropped(self):
        g, world, plane = planned()
        d = deps_for(plane)
        ex = graph.GraphExecutor(d, GraphConfig())
        gs = GraphState("run")
        starting = ex.advance(g, gs)
        ex.start(starting, g, gs)
        d.pool.wait()
        gs.in_flight.clear()                         # as if reconciled away
        ex.advance(g, gs)
        self.assertEqual(gs.done, set())


class Loops(unittest.TestCase):
    def run_loop(self, failing, guard=None):
        repo = repair.Repo(failing=failing)
        g = repair.repair_graph(guard)
        return repo, g, drive(g, repair.deps(repo))

    def test_the_declaration_is_checked(self):
        g = repair.repair_graph()
        self.assertEqual(validate_loops(g), [])
        self.assertEqual(structural_checks(g), [])   # a loop is not a dependency cycle
        g.loops["green"] = Loop(until=Criterion("model_says"), progress=graph.REPAIR_PROGRESS,
                                terminates_because="it will")
        self.assertEqual(len(validate_loops(g)), 2)
        g.loops["pr"] = g.loops.pop("green")
        self.assertTrue(any("compound node with a body" in p for p in validate_loops(g)))

    def test_it_goes_round_until_the_tests_pass(self):
        repo, g, gs = self.run_loop((7, 4, 2, 0))
        self.assertEqual(gs.done, set(g.nodes))
        self.assertEqual([e["verdict"] for e in events(gs, "boundary") if e["node"] == "green"],
                         ["again", "again", "again", "exit"])
        self.assertEqual(gs.loop_state["green"].iterations, 4)
        # The first pass had no feedback; each later one had the last result.
        self.assertEqual([p["feedback"] for p in repo.patches],
                         [None, {"failing": 7, "of": 40}, {"failing": 4, "of": 40},
                          {"failing": 2, "of": 40}])
        self.assertEqual(repo.effects, {"write_patch": 4, "open_pr": 1})
        self.assertEqual(repo.prs, ["patch_4"])

    def test_no_progress_stops_it_before_the_cap(self):
        repo, g, gs = self.run_loop((7, 4, 4, 4, 4, 4))
        self.assertEqual(gs.loop_state["green"].iterations, 4)
        self.assertEqual(gs.errors["green"], "green: no progress in 2 iterations")
        self.assertEqual(gs.failed, {"green"})
        self.assertEqual(gs.skipped, {"pr"})
        self.assertEqual(repo.prs, [])
        self.assertTrue(gs.finished(g))

    def test_slow_progress_meets_the_iteration_cap(self):
        repo, g, gs = self.run_loop((9, 8, 7, 6, 5, 4, 3))
        self.assertEqual(gs.errors["green"], "green: iteration cap (5)")
        self.assertEqual(len(repo.patches), 5)

    def test_the_cost_cap_counts_what_the_body_actually_spent(self):
        repo, g, gs = self.run_loop((9, 8, 7, 6, 5, 4, 3),
                                    LoopGuard(max_iterations=50, max_total_cost_usd=0.30))
        self.assertIn("cost cap", gs.errors["green"])
        self.assertEqual(len(repo.patches), 3)       # 3 x (0.10 + 0.01) crosses 0.30

    def test_no_worse_is_not_progress(self):
        repo, g, gs = self.run_loop((5, 5, 5, 5))
        self.assertEqual(gs.loop_state["green"].iterations, 3)   # one baseline, two flat
        self.assertIn("no progress", gs.errors["green"])

    def test_the_bound_in_the_termination_argument_holds(self):
        """With progress measured against the BEST value so far, a loop over
        a count bounded by `suite` makes at most 1 + suite * r passes, where r
        is require_progress_every: one baseline, at most suite - 1
        improvements each preceded by at most r - 1 flat passes, and r flat
        passes at the end. Whatever the patches do."""
        import random
        rng = random.Random(40)
        for _ in range(60):
            suite = rng.randint(1, 6)
            script = [rng.randint(1, suite) for _ in range(30)]
            repo = repair.Repo(failing=script, suite=suite)
            guard = LoopGuard(max_iterations=50, max_total_cost_usd=1e9)
            gs = drive(repair.repair_graph(guard), repair.deps(repo))
            self.assertLessEqual(gs.loop_state["green"].iterations,
                                 1 + suite * guard.require_progress_every, script)

    def test_the_first_pass_can_be_the_last(self):
        repo, g, gs = self.run_loop((0,))
        self.assertEqual(gs.loop_state["green"].iterations, 1)
        self.assertEqual(len(repo.patches), 1)
        self.assertEqual(repo.prs, ["patch_1"])


class DynamicGraphs(unittest.TestCase):
    def setup(self, customers=230):
        g, world, plane = planned(world=World(customers=customers))
        convert = migration.undecomposed(g, world)
        return g, world, plane, convert

    def test_the_plan_cannot_know_how_many_batches_there_are(self):
        g, world, plane, convert = self.setup()
        self.assertEqual(g.children(convert), [])
        gs = drive(g, deps_for(plane))               # nobody expands it
        self.assertIn("compound nodes nobody decomposed", gs.stopped)

    def test_partition_finishing_adds_the_batches(self):
        g, world, plane, convert = self.setup()
        before = len(g.nodes)
        gs = drive(g, deps_for(plane, expand=expand_batches(g, world)))
        self.assertEqual(gs.stopped, "")
        self.assertEqual(len(world.batches), 5)      # four of 50 and one of 30
        self.assertEqual(len(g.nodes), before + 5 + 1 + 15)
        self.assertEqual(gs.done, set(g.nodes))
        self.assertEqual(world.v3, world.v2)
        self.assertFalse(world.v2_enabled)
        self.assertEqual(len(events(gs, "graph_mutated")), 1)

    def test_replay_rebuilds_the_same_graph_without_asking_anything(self):
        g, world, plane, convert = self.setup()
        created = Event("graph_created", 0.0, {"graph": json.loads(g.to_json())}, 1)
        gs = drive(g, deps_for(plane, expand=expand_batches(g, world)))
        log = [created] + [Event(k, 0.0, p, i + 2) for i, (k, p) in enumerate(gs.log)]
        again = rebuild_graph(log)
        self.assertEqual(again.nodes, g.nodes)
        self.assertEqual(json.loads(again.to_json()), json.loads(g.to_json()))

    def test_a_mutation_is_all_or_nothing(self):
        g, world, plane, convert = self.setup()
        gs, size = GraphState("run"), len(g.nodes)
        ok = Node("x1", convert, "primitive", "one", tool="count_rows")
        for bad, error in [
                ((ok, Node("n1", convert, "primitive", "dup", tool="count_rows")), DuplicateNode),
                ((ok, Node("x2", convert, "primitive", "d", tool="count_rows",
                           depends_on=["nowhere"])), DanglingDependency),
                ((ok, Node("x2", "nowhere", "primitive", "d", tool="count_rows")),
                 DanglingDependency),
                ((ok, ok), DuplicateNode)]:
            with self.assertRaises(error):
                apply_mutation(gs, g, GraphMutation("add_subtree", bad))
            self.assertEqual(len(g.nodes), size)     # `ok` was not added either

    def test_a_subtree_with_a_node_in_flight_is_not_replaced(self):
        g, world, plane = planned()
        convert = g.resolve(CONVERT)
        running = g.resolve("convert batch 3")
        gs = GraphState("run", in_flight={running}, done={g.resolve("validate batch 3")})
        new = (Node("y", convert, "primitive", "all at once", tool="count_rows",
                    produces=[{"name": "converted_rows", "kind": "value"}]),)
        with self.assertRaises(MutationConflict):
            apply_mutation(gs, g, GraphMutation("replace_subtree", new, root=convert))
        gs.in_flight.clear()
        apply_mutation(gs, g, GraphMutation("replace_subtree", new, root=convert))
        self.assertEqual([c.id for c in g.children(convert)], ["y"])
        self.assertEqual(gs.done, set())             # what the old subtree did is not the plan's
        self.assertEqual(structural_checks(g), [])

    def test_a_refused_mutation_is_logged_and_the_run_goes_on(self):
        g, world, plane, convert = self.setup()
        def bad_expand(node, values):
            if node.tool == "partition":
                return GraphMutation("add_subtree", (Node("z", "nowhere", "primitive", "x"),))
        gs = drive(g, deps_for(plane, expand=bad_expand))
        self.assertEqual(len(events(gs, "mutation_refused")), 1)
        self.assertIn("compound nodes nobody decomposed", gs.stopped)


if __name__ == "__main__":
    unittest.main()
