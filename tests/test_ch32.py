"""Chapter 32: the task graph, the plan verifier, the four detectors and the
hierarchical planner, on the chapter's own example."""
import json
import unittest
from types import SimpleNamespace

from tests import _path  # noqa: F401
from tests._path import COMPANION
import model
import fakes
import taskgraph as tg
from taskgraph import (Artifact, Criterion, HierarchicalPlanner, Node, PlanBudget,
                       PlannerConfig, Problem, TaskGraph, criterion_from, depth_limited,
                       over_decomposed, parse_json, phantoms, should_decompose,
                       similarity, structural_checks, validate_args, verify_plan,
                       _is_restatement)
from migration import CONVERT, GOAL, PlannerModel, World, make_registry

PRINTED_FRAGMENT = (COMPANION / "listings" / "ch32" / "32_02_json.json")


def planner(*flaws, cfg=PlannerConfig(), budget=5.0):
    """A planner over a fresh world, with the scripted model on every route."""
    model.clear_routes()
    world, brain = World(), PlannerModel(*flaws)
    registry = make_registry(world)
    fakes.use(fakes.PolicyTransport(brain), prefix="")
    g = HierarchicalPlanner("fake-planner", registry, cfg).plan(GOAL, PlanBudget(budget))
    return g, world, registry, brain


def kinds(problems):
    return sorted(p.kind for p in problems)


def run(g: TaskGraph, registry, limit=200):
    """The loop Chapter 40 elaborates: call whatever ready() offers."""
    done, waves = set(), []
    while len(done) < len(g.primitives()) and len(waves) < limit:
        wave = g.ready(done)
        if not wave:
            break
        for n in wave:
            out = registry.execute(SimpleNamespace(name=n.tool, arguments=n.args))
            assert not out.startswith("ERROR"), f"{n.goal}: {out}"
        done |= {n.id for n in wave}
        waves.append([n.goal for n in wave])
    return done, waves


def small() -> TaskGraph:
    """root -> a (produces x), b (consumes x), c (after b)."""
    return TaskGraph.from_json({"root": "r", "nodes": [
        {"id": "r", "kind": "compound", "goal": "root"},
        {"id": "a", "parent": "r", "kind": "primitive", "goal": "make x", "tool": "t",
         "produces": [{"name": "x", "kind": "value"}]},
        {"id": "b", "parent": "r", "kind": "primitive", "goal": "use x", "tool": "t",
         "consumes": ["x"], "produces": [{"name": "y", "kind": "value"}]},
        {"id": "c", "parent": "r", "kind": "primitive", "goal": "finish", "tool": "t",
         "depends_on": ["b"], "done_when": {"kind": "tool_check", "expr": "ok()"}}]})


class Representation(unittest.TestCase):
    def test_the_printed_fragment_loads_and_round_trips(self):
        g = TaskGraph.from_json(PRINTED_FRAGMENT.read_text())
        self.assertEqual(g.root, "n0")
        n2 = g.nodes["n2"]
        self.assertEqual(n2.produces, [Artifact("converted_rows", "value")])
        self.assertEqual(n2.done_when, Criterion("assertion", "converted_rows == 400"))
        again = TaskGraph.from_json(g.to_json())
        self.assertEqual(again.nodes, g.nodes)

    def test_serialisation_is_one_node_per_line_and_omits_defaults(self):
        lines = small().to_json().splitlines()
        self.assertEqual(len(lines), 2 + 4)                 # header, four nodes, footer
        self.assertNotIn("max_attempts", lines[1])
        self.assertNotIn("done_when", lines[2])             # model_says is the default

    def test_a_criterion_is_read_from_a_dictionary_or_a_line(self):
        self.assertEqual(criterion_from({"kind": "tool_check", "expr": "ok()"}),
                         Criterion("tool_check", "ok()"))
        self.assertEqual(criterion_from("assertion: len(batches) == 8"),
                         Criterion("assertion", "len(batches) == 8"))
        self.assertEqual(criterion_from("artifact_valid"), Criterion("artifact_valid"))
        self.assertIsNone(criterion_from(None))
        self.assertIsNone(criterion_from("when it looks right"))

    def test_ancestors_are_root_first_and_exclude_the_node(self):
        g, *_ = planner()
        leaf = next(n for n in g.primitives() if n.goal == "convert batch 3")
        self.assertEqual([a.goal for a in g.ancestors(leaf.id)],
                         [GOAL, CONVERT, "migrate batch 3"])
        self.assertEqual(g.ancestors(g.root), [])


class Ready(unittest.TestCase):
    def test_artifacts_order_nodes_without_a_depends_on(self):
        g = small()
        self.assertEqual([n.id for n in g.ready(set())], ["a"])
        self.assertEqual([n.id for n in g.ready({"a"})], ["b"])
        self.assertEqual([n.id for n in g.ready({"a", "b"})], ["c"])
        self.assertEqual(g.ready({"a", "b", "c"}), [])

    def test_a_leaf_waits_for_what_its_ancestors_wait_for(self):
        g, *_ = planner()
        first = {n.goal for n in g.ready(set())}
        self.assertEqual(first, {"snapshot the v2 billing tables",
                                 "partition customers into batches of 50"})

    def test_a_compound_is_done_when_its_leaves_are(self):
        g, *_ = planner()
        reconcile = next(n for n in g.nodes.values() if n.tool == "reconcile_totals")
        under_convert = {i for i in g.descendants(g.resolve(CONVERT))
                         if g.nodes[i].kind == "primitive"}
        setup = {n.id for n in g.ready(set())}
        almost = setup | set(sorted(under_convert)[:-1])
        self.assertNotIn(reconcile, g.ready(almost))
        self.assertIn(reconcile, g.ready(setup | under_convert))    # leaves only
        self.assertIn(reconcile, g.ready(setup | {g.resolve(CONVERT)}))   # or the compound

    def test_the_whole_plan_runs_in_dependency_order(self):
        g, world, registry, _ = planner()
        done, waves = run(g, registry)
        self.assertEqual(len(done), len(g.primitives()))
        self.assertEqual(len(waves[1]), 8)                  # eight validations at once
        self.assertEqual(waves[-2], ["reconcile totals between v2 and v3"])
        self.assertEqual(waves[-1], ["disable v2 endpoints"])
        self.assertEqual(world.v3, world.v2)
        self.assertFalse(world.v2_enabled)
        self.assertEqual(json.loads(world.reconcile_totals())["difference_cents"], 0)

    def test_an_unproduced_artifact_means_never_ready(self):
        g = small()
        g.nodes["a"].produces = []
        self.assertEqual([n.id for n in g.ready(set())], ["a"])
        self.assertEqual(g.ready({"a"}), [])                # b and c are stuck, visibly


class Scope(unittest.TestCase):
    def test_scope_is_what_a_node_could_wait_for(self):
        g, *_ = planner()
        batch3 = g.resolve("migrate batch 3")
        names = {a.name for a in g.artifacts_in_scope(batch3)}
        self.assertLessEqual({"snapshot_id", "batches", "converted_batch_2"}, names)
        self.assertNotIn("converted_batch_3", names)        # its own
        self.assertNotIn("rows_3", names)                   # its descendant's
        self.assertNotIn("converted_rows", names)           # its parent's: not there until we finish
        self.assertNotIn("difference_cents", names)         # reconcile waits for us

    def test_a_decomposition_is_told_what_its_siblings_produce(self):
        _, _, _, brain = planner()
        requests = model._ROUTES[0][2].requests
        prompt = next(r["messages"][-1]["content"] for r in requests
                      if "GOAL: migrate batch 0" in r["messages"][-1]["content"])
        self.assertIn("converted_batch_7", prompt)          # a LATER sibling
        self.assertIn(f"THIS SITS UNDER: ['{GOAL}', '{CONVERT}']", prompt)


class Structure(unittest.TestCase):
    def test_a_sound_graph_has_no_problems(self):
        self.assertEqual(structural_checks(small()), [])
        g, *_ = planner()
        self.assertEqual(structural_checks(g), [])

    def check(self, mutate, kind, node=None):
        g = small()
        mutate(g)
        found = structural_checks(g)
        self.assertIn(kind, kinds(found), [p.render() for p in found])
        if node:
            self.assertIn(node, [p.node_id for p in found if p.kind == kind])

    def test_each_structural_defect_is_named(self):
        self.check(lambda g: setattr(g.nodes["b"], "parent", "zz"), "parent does not exist", "b")
        self.check(lambda g: setattr(g.nodes["c"], "parent", "a"), "parent is primitive", "c")
        self.check(lambda g: setattr(g.nodes["c"], "parent", None), "second root", "c")
        self.check(lambda g: g.nodes["c"].depends_on.append("zz"), "depends on unknown node", "c")
        self.check(lambda g: g.nodes["b"].consumes.append("zz"),
                   "consumes an artifact nothing produces", "b")
        self.check(lambda g: g.nodes["c"].produces.append(Artifact("x", "value")),
                   "artifact produced twice")
        self.check(lambda g: g.add(Node("d", "r", "compound", "empty")),
                   "compound with no subtasks", "d")
        self.check(lambda g: g.nodes["r"].produces.append(Artifact("total", "value")),
                   "promises an artifact nothing beneath it makes", "r")

    def test_a_dependency_cycle_is_a_cycle(self):
        self.check(lambda g: g.nodes["b"].depends_on.append("c"), "cycle")

    def test_consuming_before_the_producer_can_run_is_an_inversion(self):
        # a makes x for b; now a is told to wait for c, which waits for b.
        g = small()
        g.nodes["a"].depends_on.append("c")
        found = [p for p in structural_checks(g) if p.kind == "dependency inversion"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].node_id, "b")
        self.assertIn("'x'", found[0].detail)
        self.assertEqual(g.ready(set()), [])                # and it would have deadlocked

    def test_a_compound_cannot_consume_what_is_made_inside_it(self):
        g = small()
        g.nodes["r"].consumes.append("x")
        self.assertIn("dependency inversion", kinds(structural_checks(g)))

    def test_a_parent_and_its_child_may_declare_the_same_artifact(self):
        g = small()
        g.nodes["r"].produces.append(Artifact("y", "value"))
        self.assertEqual(structural_checks(g), [])

    def test_a_large_graph_is_checked_without_recursion(self):
        g = TaskGraph.from_json({"root": "r", "nodes": [
            {"id": "r", "kind": "compound", "goal": "chain"}]})
        for i in range(3000):
            g.add(Node(f"s{i}", "r", "primitive", f"step {i}", tool="t",
                       depends_on=[f"s{i - 1}"] if i else []))
        self.assertEqual(structural_checks(g), [])
        g.nodes["s0"].depends_on.append("s2999")
        self.assertEqual(kinds(structural_checks(g)), ["cycle"])


class Verification(unittest.TestCase):
    def test_arguments_are_checked_against_the_tool_schema(self):
        reg = make_registry(World())
        self.assertIsNone(validate_args(reg["validate_batch"], {"batch": 3}))
        self.assertIn("missing 'batch'", validate_args(reg["validate_batch"], {}))
        self.assertIn("should be integer", validate_args(reg["validate_batch"], {"batch": "3"}))
        self.assertIn("should be integer", validate_args(reg["validate_batch"], {"batch": True}))
        self.assertIn("unknown argument", validate_args(reg["partition"], {"size": 50, "by": "id"}))
        self.assertIn("must be one of", validate_args(reg["disable_endpoints"], {"version": "v3"}))
        self.assertIsNone(validate_args(reg["validate_batch"], {"batch": "${batch_index}"}))

    def test_the_free_checks_find_what_they_should(self):
        g, _, registry, brain = planner()
        self.assertEqual(g.unresolved, [])
        before = len(brain.seen)
        leaf = next(n for n in g.primitives() if n.tool == "partition")
        leaf.tool = "partition_customers"
        other = next(n for n in g.primitives() if n.tool == "convert_batch")
        other.args = {"batch": "three"}
        found = verify_plan(g, registry, PlanBudget(1.00))
        self.assertEqual(kinds(found), ["arguments", "no such tool", "over budget"])
        self.assertEqual(next(p for p in found if p.kind == "over budget").detail, "1.48 > 1.00")
        # Completeness is the only check that costs anything: one call per compound.
        self.assertEqual(brain.seen[before:], ["complete?"] * len(g.compounds()))

    def test_parse_json_takes_the_object_out_of_a_chatty_reply(self):
        self.assertEqual(parse_json('Sure:\n```json\n{"missing": []}\n```\nDone.'), {"missing": []})
        self.assertEqual(parse_json('Here you go {"a": {"b": 1}} hope it helps'), {"a": {"b": 1}})
        for bad in ("", "no object here", '{"a": ', "[1, 2]"):
            with self.assertRaises(ValueError):
                parse_json(bad)


class Detectors(unittest.TestCase):
    def graph(self, nodes: int, steps: int) -> TaskGraph:
        """A flat plan with `nodes` nodes whose leaves total `steps` steps."""
        g = TaskGraph.from_json({"root": "r", "nodes": [
            {"id": "r", "kind": "compound", "goal": "root"}]})
        leaves = nodes - 1
        for i in range(leaves):
            g.add(Node(f"l{i}", "r", "primitive", f"leaf {i}", tool="t",
                       est_steps=steps // leaves + (1 if i < steps % leaves else 0)))
        return g

    def test_over_decomposition_on_the_plans_of_section_32_9(self):
        # (nodes, steps of work) for the rows of the table, and whether the
        # rule of thumb under it says "over-decomposed".
        for nodes, steps, expected in [(5, 8, False), (14, 8, True),          # short
                                       (19, 25, False), (48, 25, True),       # medium
                                       (26, 50, False), (62, 50, False), (141, 50, True)]:
            with self.subTest(nodes=nodes, steps=steps):
                self.assertEqual(over_decomposed(self.graph(nodes, steps)), expected)

    def test_a_phantom_produces_nothing_and_nothing_checks_it(self):
        g = small()
        self.assertEqual(phantoms(g), [])                   # c has a tool check
        g.nodes["c"].done_when = Criterion.model_says()
        self.assertEqual(phantoms(g), ["c"])

    def test_restatement(self):
        root = Node("n0", None, "compound", GOAL)
        self.assertTrue(_is_restatement(["Migrate the customers."], root))
        self.assertTrue(_is_restatement(["migrate the customers", "from billing v2 to v3"], root))
        real = ["Snapshot the v2 billing tables", "Partition customers into batches of 50",
                "For each batch: validate, convert, verify",
                "Reconcile totals between v2 and v3", "Disable v2 endpoints"]
        self.assertFalse(_is_restatement(real, root))
        self.assertFalse(_is_restatement(["write the rollback runbook"], root))

    def test_similarity_is_an_overlap_of_content_words(self):
        self.assertEqual(similarity("Migrating the customers", "migrate 400 customers to v3"), 1.0)
        self.assertEqual(similarity("", "anything"), 0.0)
        self.assertLess(similarity("rotate the API keys", "migrate 400 customers to v3"), 0.2)


class DepthControl(unittest.TestCase):
    def setUp(self):
        model.clear_routes()
        self.brain = PlannerModel()
        fakes.use(fakes.PolicyTransport(self.brain), prefix="")
        self.p = HierarchicalPlanner("fake-planner", make_registry(World()), PlannerConfig())
        self.root = Node("n0", None, "compound", GOAL, est_steps=40)
        self.p._graph = TaskGraph({"n0": self.root}, "n0")

    def test_the_two_cheap_rules_cost_no_model_call(self):
        cfg = PlannerConfig(max_depth=3, primitive_step_threshold=3)
        self.assertFalse(should_decompose(self.root, self.p, 3, cfg))       # depth
        small_node = Node("n1", "n0", "compound", "a small thing", est_steps=3)
        self.assertFalse(should_decompose(small_node, self.p, 1, cfg))      # estimate
        self.assertEqual(self.brain.seen, [])

    def test_the_probe_is_the_decomposition_and_is_paid_for_once(self):
        self.assertTrue(should_decompose(self.root, self.p, 0, self.p.cfg))
        self.assertEqual(self.brain.seen, ["decompose"])
        specs = self.p._decompose(self.root, self.p._graph, 0)
        self.assertEqual(len(specs), 5)
        self.assertEqual(self.brain.seen, ["decompose"])                    # reused
        self.p._decompose(self.root, self.p._graph, 0)
        self.assertEqual(self.brain.seen, ["decompose", "decompose"])       # and only once

    def test_an_atomic_probe_and_a_restating_probe_both_stop_the_recursion(self):
        for flaw in ("atomic", "restates"):
            g, _, _, brain = planner(flaw)
            self.assertEqual(len(g.nodes), 1, flaw)
            self.assertEqual(g.nodes["n0"].kind, "primitive")
            self.assertEqual(brain.seen[0], "decompose")


class Planner(unittest.TestCase):
    def test_the_plan_of_section_32_4_2(self):
        g, _, _, brain = planner()
        self.assertEqual(g.unresolved, [])
        self.assertEqual(len(g.nodes), 1 + 5 + 9 + 24)       # 8 batches and a count
        self.assertEqual(len(g.compounds()), 10)
        self.assertEqual([c.goal for c in g.children(g.root)],
                         ["snapshot the v2 billing tables",
                          "partition customers into batches of 50", CONVERT,
                          "reconcile totals between v2 and v3", "disable v2 endpoints"])
        # One decomposition per compound, no call for a leaf whose parent
        # named its tool, one completeness check per compound, no repair.
        self.assertEqual(brain.seen.count("decompose"), 10)
        self.assertEqual(brain.seen.count("primitive"), 0)
        self.assertEqual(brain.seen.count("complete?"), 10)
        self.assertEqual(brain.seen.count("repair"), 0)

    def test_estimates_roll_up(self):
        g, *_ = planner()
        self.assertEqual(g.nodes[g.resolve(CONVERT)].est_steps, 33)
        self.assertEqual(g.nodes[g.root].est_steps, 37)
        self.assertAlmostEqual(g.nodes[g.root].est_cost_usd, 1.48)
        self.assertAlmostEqual(sum(n.est_cost_usd for n in g.primitives()), 1.48)
        self.assertFalse(over_decomposed(g))

    def test_strategy_follows_the_level(self):
        planner()
        prompts = [r["messages"][-1]["content"] for r in model._ROUTES[0][2].requests]
        strategy = {p.split("GOAL: ")[1].splitlines()[0]: p.split("STRATEGY: ")[1].split(":")[0]
                    for p in prompts if p.startswith("Break this goal")}
        self.assertEqual(strategy[GOAL], "procedural")
        self.assertEqual(strategy[CONVERT], "goal-directed")        # it has an assertion
        self.assertEqual(strategy["migrate batch 0"], "goal-directed")

    def test_one_round_of_repair_fixes_what_was_listed(self):
        g, world, registry, brain = planner("phantom", "wrong_tool")
        self.assertEqual(brain.seen.count("repair"), 1)
        self.assertEqual(g.unresolved, [])
        self.assertNotIn("monitor for 24 hours", [n.goal for n in g.nodes.values()])
        self.assertEqual(len(g.nodes), 39)
        done, _ = run(g, registry)
        self.assertEqual(len(done), 29)
        self.assertFalse(world.v2_enabled)

    def test_the_problems_the_repair_was_shown(self):
        planner("phantom", "wrong_tool")
        repair = next(r["messages"][-1]["content"] for r in model._ROUTES[0][2].requests
                      if r["messages"][-1]["content"].startswith("This plan was checked"))
        self.assertIn("no such tool: disable_endpoint", repair)
        self.assertIn("'n6: no such tool'", repair)                 # the phantom names none
        self.assertIn("phantom", repair)
        self.assertIn("Do not restructure the plan", repair)

    def test_a_missing_step_is_found_by_the_completeness_check(self):
        g, world, registry, brain = planner("no_reconcile")
        self.assertEqual(brain.seen.count("repair"), 1)
        self.assertEqual(g.unresolved, [])
        self.assertIn("n_reconcile", g.nodes)
        _, waves = run(g, registry)
        self.assertEqual(waves[-2:], [["reconcile totals between v2 and v3"],
                                      ["disable v2 endpoints"]])

    def test_an_inverted_dependency_is_reported_and_repaired(self):
        g, _, registry, brain = planner("inverted")
        self.assertEqual(brain.seen.count("repair"), 1)
        self.assertEqual(g.unresolved, [])
        self.assertEqual(len(run(g, registry)[0]), 29)

    def test_what_cannot_be_repaired_is_surfaced_not_retried(self):
        g, _, _, brain = planner("wrong_tool", "no_repair")
        self.assertEqual(brain.seen.count("repair"), 1)             # one round, section 32.6
        self.assertEqual(kinds(g.unresolved), ["no such tool"])

    def test_a_patch_that_does_not_apply_changes_nothing(self):
        g, _, _, brain = planner("wrong_tool", "bad_patch")
        self.assertEqual(brain.seen.count("repair"), 1)
        self.assertEqual(kinds(g.unresolved), ["no such tool"])
        self.assertEqual(len(g.nodes), 39)
        self.assertEqual(brain.seen[-1], "repair")                  # no second verification

    def test_an_over_budget_plan_says_so(self):
        g, *_ = planner("no_repair", budget=1.00)
        self.assertEqual([p.render() for p in g.unresolved], ["n0: over budget: 1.48 > 1.00"])

    def test_stopping_at_the_depth_limit_is_visible(self):
        cfg = PlannerConfig(max_depth=2)
        g, _, _, brain = planner("no_repair", cfg=cfg)
        stopped = depth_limited(g, cfg)
        self.assertEqual(len(stopped), 8)                           # the eight batches
        self.assertTrue(all(g.nodes[i].goal.startswith("migrate batch") for i in stopped))
        # Each became a leaf with no tool: the plan is not executable as it
        # stands, and verification says exactly that.
        self.assertEqual(brain.seen.count("primitive"), 8)
        self.assertEqual(kinds(g.unresolved), ["no such tool"] * 8)

    def test_remove_subtree_takes_the_waits_with_it(self):
        g, *_ = planner()
        reconcile = g.resolve("reconcile totals between v2 and v3")
        disable = g.resolve("disable v2 endpoints")
        self.assertEqual(g.nodes[disable].depends_on, [reconcile])
        g.remove_subtree(reconcile)
        self.assertEqual(g.nodes[disable].depends_on, [])
        gone = g.remove_subtree(g.resolve(CONVERT))
        self.assertEqual(len(gone), 1 + 9 + 24)
        with self.assertRaises(ValueError):
            g.remove_subtree(g.root)


if __name__ == "__main__":
    unittest.main()
