"""Chapter 15: plan representation, executor, replanning, the full agent."""
import json
import unittest
from types import SimpleNamespace

from tests import _path  # noqa: F401
import model
import fakes
from plan import Plan, Step
from executor import execute, _resolve, Blocked, should_replan
from planner import PlannerExecutor
from agent import Budget
from trace import Trace
from tools import Tool, ToolRegistry
from codebase_tools import make_registry, ORDERS_SERVICE

TASK = "The /orders endpoint returns 500 when the customer has no billing address. Find the cause."

GOOD = {"goal": "find the cause", "steps": [
    {"id": "find", "tool": "search", "args": {"pattern": "def format_address"},
     "why": "locate the formatter", "expects": "one"},
    {"id": "read", "tool": "read_file", "args": {"path": "util/addr.py"},
     "depends_on": ["find"], "why": "read it"},
    {"id": "callers", "tool": "search", "args": {"pattern": "format_address("},
     "why": "who calls it"}]}


class PlanRepresentation(unittest.TestCase):
    def test_validate_reports_every_problem_at_once(self):
        p = Plan("g", [Step("a", "search", {"pattern": "x"}),
                       Step("a", "nope", {}),
                       Step("c", "read_file", {"path": "${later.path}"})])
        errs = p.validate({"search", "read_file"})
        self.assertEqual(len(errs), 3)
        self.assertTrue(any("duplicate" in e for e in errs))
        self.assertTrue(any("no tool named 'nope'" in e for e in errs))
        self.assertTrue(any("'later'" in e for e in errs))

    def test_blast_radius(self):
        p = Plan("g", [Step("find", "s", {}), Step("read", "r", {"p": "${find.x}"}),
                       Step("patch", "p", {}, depends_on=["read"]), Step("users", "s", {})])
        self.assertEqual(p.dependents("find"), {"read", "patch"})


class Executor(unittest.TestCase):
    def test_a_bare_reference_keeps_its_type(self):
        results = {"users": {"paths": ["a.py", "b.py"]}}
        self.assertEqual(_resolve({"paths": "${users.paths}"}, results), {"paths": ["a.py", "b.py"]})
        self.assertEqual(_resolve("in ${users.paths}", results), "in ['a.py', 'b.py']")
        with self.assertRaises(Blocked):
            _resolve("${missing.x}", results)

    def test_dependents_of_a_failure_are_skipped_not_attempted(self):
        calls = []
        def fail(**_): raise ValueError("boom")
        def ok(**a): calls.append(a); return json.dumps({"v": 1})
        reg = ToolRegistry([Tool("fail", "", {}, fail), Tool("ok", "", {}, ok)])
        p = Plan("g", [Step("a", "fail", {}), Step("b", "ok", {"x": "${a.v}"}, depends_on=["a"]),
                       Step("c", "ok", {"y": 2})])
        out = execute(p, reg, Trace(), Budget())
        self.assertEqual(out["failed"], {"a", "b"})
        self.assertEqual(calls, [{"y": 2}])
        self.assertTrue(out["results"]["a"].startswith("ERROR"))

    def test_budget_allows_exactly_max_steps(self):
        reg = ToolRegistry([Tool("ok", "", {}, lambda: "fine")])
        p = Plan("g", [Step(str(i), "ok", {}) for i in range(3)])
        self.assertIsNone(execute(p, reg, Trace(), Budget(max_steps=3))["stopped"])
        self.assertIsNotNone(execute(p, reg, Trace(), Budget(max_steps=2))["stopped"])

    def test_replan_triggers_are_mechanical(self):
        spend = SimpleNamespace(fraction_spent=0.1, fraction_done=0.5)
        step = Step("find", "search", {}, expects="one")
        self.assertIsNone(should_replan(step, "util/addr.py:4: def format_address", spend))
        self.assertIn("returned 3 lines", should_replan(step, "a\nb\nc", spend))
        self.assertIn("failed", should_replan(step, "ERROR x", spend))
        late = SimpleNamespace(fraction_spent=0.7, fraction_done=0.2)
        self.assertEqual(should_replan(Step("x", "s", {}), "fine", late), "on track to exhaust budget")


class PlannerAgent(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def answer(self, request):
        results = request["messages"][-1]["content"]
        assert "def format_address" in results and "addr.line1" in results
        return fakes.response(calls=[("finish", {"answer": "util/addr.py:format_address "
                                                  "does not handle a None address."})])

    def test_plan_execute_answer(self):
        t = fakes.ScriptedTransport([fakes.response(calls=[("submit_plan", GOOD)]), self.answer])
        fakes.use(t)
        r = PlannerExecutor("Answer questions about the repository.",
                            make_registry(ORDERS_SERVICE), "fake").run(TASK)
        self.assertEqual(r.stopped_because, "finished")
        self.assertIn("format_address", r.answer)
        kinds = [(s.kind, s.attributes.get("purpose", s.name)) for s in r.trace.spans]
        self.assertEqual(kinds, [("model", "plan"), ("tool", "search"), ("tool", "read_file"),
                                 ("tool", "search"), ("model", "answer")])
        self.assertEqual([x["function"]["name"] for x in t.requests[0]["tools"]], ["submit_plan"])

    def test_invalid_plan_is_returned_to_the_planner_with_all_problems(self):
        bad = {"goal": "g", "steps": [{"id": "a", "tool": "grep", "args": {}},
                                      {"id": "a", "tool": "search", "args": {"pattern": "x"}}]}
        t = fakes.ScriptedTransport([fakes.response(calls=[("submit_plan", bad)]),
                                     fakes.response(calls=[("submit_plan", GOOD)]), self.answer])
        fakes.use(t)
        r = PlannerExecutor("x", make_registry(ORDERS_SERVICE), "fake").run(TASK)
        self.assertEqual(r.stopped_because, "finished")
        rejected = t.requests[1]["messages"][-1]["content"]
        self.assertTrue(rejected.startswith("REJECTED"))
        self.assertIn("no tool named 'grep'", rejected)
        self.assertIn("duplicate step id 'a'", rejected)

    def test_failed_step_triggers_one_full_replan(self):
        broken = json.loads(json.dumps(GOOD))
        broken["steps"][1]["args"]["path"] = "util/adr.py"
        t = fakes.ScriptedTransport([fakes.response(calls=[("submit_plan", broken)]),
                                     fakes.response(calls=[("submit_plan", GOOD)]), self.answer])
        fakes.use(t)
        r = PlannerExecutor("x", make_registry(ORDERS_SERVICE), "fake").run(TASK)
        self.assertEqual(r.stopped_because, "finished")
        self.assertIn("EXECUTED with failures", t.requests[1]["messages"][-1]["content"])


if __name__ == "__main__":
    unittest.main()
