"""Chapter 88: what the chapter says a graph framework does, held to the framework.

These tests need the packages in frameworks/requirements.txt and are skipped
without them: the rest of the repository is standard library only, and this
is the one chapter whose subject is somebody else's code. When an upgrade
changes one of these behaviours, this is the file that says so (section 88.8).
"""
import asyncio
import importlib.util
import sys
import unittest

from tests import _path  # noqa: F401
from tests._path import COMPANION

HAVE = all(importlib.util.find_spec(m) for m in ("langgraph", "langchain_core"))
HAVE_WORKFLOWS = importlib.util.find_spec("workflows") is not None


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, COMPANION / "frameworks" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(HAVE, "needs frameworks/requirements.txt")
class LangGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lg = load("ch88_langgraph")

    def test_refund_requires_approval_and_resumes(self):
        lg, far = self.lg, self.lg.Far()
        app, saver, cfg, out = lg.to_the_interrupt(far)
        pending = app.get_state(cfg).tasks[0].interrupts[0].value
        self.assertEqual(pending["action"], "issue_refund")
        self.assertEqual(out["__interrupt__"][0].value, pending)
        self.assertEqual(far.refunds, [])                         # nothing before approval
        app.invoke(lg.Command(resume="approve"), cfg)
        self.assertEqual(len(far.refunds), 1)                     # exactly one after

    def test_a_denial_goes_back_to_the_model_and_refunds_nothing(self):
        lg, far = self.lg, self.lg.Far()
        app, saver, cfg, _ = lg.to_the_interrupt(far)
        out = app.invoke(lg.Command(resume="customer already refunded"), cfg)
        self.assertEqual(far.refunds, [])
        self.assertEqual(out["messages"][-1].content, "I could not issue that refund.")

    def test_what_is_before_the_interrupt_runs_again(self):
        """Section 88.2.1, and the test section 88.6.1 says teams do not write."""
        lg, far = self.lg, self.lg.Far()
        app, saver, cfg, _ = lg.to_the_interrupt(far, comment_first=True)
        self.assertEqual(far.comments, 1)
        app.invoke(lg.Command(resume="approve"), cfg)
        self.assertEqual(far.approval_runs, 2)                    # the node, from its first line
        self.assertEqual(far.comments, 2)                         # and its effect with it

    def test_the_trace_the_chapter_prints(self):
        rows = self.lg.trace()
        self.assertEqual([r["step"] for r in rows], [-1, 0, 1, 2, 3, 4])
        self.assertEqual([r["next"] for r in rows],
                         [("__start__",), ("model",), ("approval",), ("tools",), ("model",), ()])
        self.assertEqual([r["messages"] for r in rows], [0, 1, 2, 2, 3, 4])
        at_approval = rows[2]["pending"]
        self.assertIn("__interrupt__", at_approval)               # kept beside the checkpoint,
        self.assertIn("__resume__", at_approval)                  # and so is the answer

    def test_the_answers_in_the_table(self):
        found = self.lg.answers()
        self.assertTrue(found["two writers, no reducer"].startswith("InvalidUpdateError"))
        self.assertEqual(found["two writers, a reducer"], 3)
        self.assertEqual(found["default step limit"], 10007)
        self.assertEqual(found["kept from the failed step"], ["__error__", "seen"])
        self.assertEqual(found["runs after the retry"], {"ok": 1, "flaky": 2})
        self.assertFalse(found["an interrupt writes a checkpoint"])
        self.assertEqual(found["approval node ran"], 2)
        self.assertEqual(found["two interrupts, answers"], ["A1", "A2"])
        self.assertEqual(found["two interrupts, node ran"], 3)

    def test_going_back_to_an_answered_approval(self):
        """Section 88.5.2. The middle case is the one to know about."""
        found = self.lg.forks()
        self.assertEqual(found["replay"], {"asks again": True, "refunds": 1})
        self.assertEqual(found["a different answer, same checkpoint"]["refunds"], 2)
        self.assertEqual(found["a different answer, same checkpoint, keyed tool"],
                         {"refunds": 1})                          # 24.3 is what held
        self.assertEqual(found["a different answer, on a fork"],
                         {"refunds": 1, "says": "I could not issue that refund."})

    def test_names_the_chapter_uses(self):
        import inspect
        from langgraph.checkpoint.memory import InMemorySaver, MemorySaver
        from langgraph.graph import StateGraph
        from langgraph.store.base import BaseStore
        self.assertIs(MemorySaver, InMemorySaver)
        self.assertIn("store", inspect.signature(StateGraph.compile).parameters)
        self.assertTrue(hasattr(BaseStore, "search"))
        if importlib.util.find_spec("langgraph.checkpoint.postgres"):
            from langgraph.checkpoint.postgres import PostgresSaver
            self.assertTrue(hasattr(PostgresSaver.from_conn_string, "__wrapped__"))  # a context manager
        if importlib.util.find_spec("langchain"):
            import langchain.agents
            self.assertTrue(hasattr(langchain.agents, "create_agent"))
            from langchain.agents import middleware
            for name in ("HumanInTheLoopMiddleware", "SummarizationMiddleware",
                         "ModelFallbackMiddleware", "ModelRetryMiddleware",
                         "ModelCallLimitMiddleware"):
                self.assertTrue(hasattr(middleware, name), name)
            self.assertFalse(hasattr(langchain.agents, "AgentExecutor"))


@unittest.skipUnless(HAVE_WORKFLOWS, "needs frameworks/requirements.txt")
class Workflows(unittest.TestCase):
    def test_the_event_driven_version_asks_first_too(self):
        wf = load("ch88_workflows")
        approved = asyncio.run(wf.one_run("approve"))
        self.assertEqual(approved["asked"]["refunds when asked"], 0)
        self.assertEqual((approved["result"], approved["refunds"]), ("Done: refund ok", 1))
        denied = asyncio.run(wf.one_run("not today"))
        self.assertEqual(denied["refunds"], 0)
        self.assertIn("denied", denied["result"])


if __name__ == "__main__":
    unittest.main()
