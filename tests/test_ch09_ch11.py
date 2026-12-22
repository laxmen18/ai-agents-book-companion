"""Chapter 9 (adapter) and Chapter 11 (loop, registry, trace, hardening)."""
import json
import unittest
import unittest.mock

from tests import _path  # noqa: F401
import model
import fakes
from model import Message, ToolCall, ProviderA, MalformedToolCall
from tools import Tool, ToolRegistry
from agent import Agent, Budget, fit_to_window, estimate_tokens, call_fingerprint
import agent_v1
from codebase_tools import make_registry, ORDERS_SERVICE
from policies import orders_debugger


def echo_registry():
    return ToolRegistry([Tool("echo", "Echo text.",
                              {"type": "object", "properties": {"text": {"type": "string"}}},
                              lambda text: f"echo: {text}")])


class Adapter(unittest.TestCase):
    def test_round_trip_through_the_wire_format(self):
        a = ProviderA()
        msgs = [Message("system", "s"), Message("user", "u"),
                Message("assistant", None, [ToolCall("c1", "echo", {"text": "x"})]),
                Message("tool", "echo: x", tool_call_id="c1")]
        wire = a.encode_messages(msgs)
        self.assertEqual(wire[2]["tool_calls"][0]["function"]["arguments"], '{"text": "x"}')
        self.assertEqual(wire[3], {"role": "tool", "tool_call_id": "c1", "content": "echo: x"})
        c = a.decode(fakes.response(calls=[("echo", {"text": "y"})], usage=(50, 5)))
        self.assertEqual(c.stop_reason, "tool_calls")
        self.assertEqual(c.message.tool_calls[0].arguments, {"text": "y"})
        self.assertEqual((c.input_tokens, c.output_tokens), (50, 5))

    def test_unknown_finish_reason_is_an_error_not_a_stop(self):
        r = fakes.response(content="x")
        r["choices"][0]["finish_reason"] = "content_filter"
        self.assertEqual(ProviderA().decode(r).stop_reason, "error")

    def test_malformed_arguments_raise_with_the_raw_text(self):
        r = fakes.response(calls=[("echo", {"text": "x"})])
        r["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"] = '{"text": "x'
        with self.assertRaises(MalformedToolCall) as cm:
            ProviderA().decode(r)
        self.assertIn('{"text": "x', cm.exception.raw_arguments)

    def test_complete_routes_by_prefix_and_omits_empty_tools(self):
        model.clear_routes()
        t = fakes.ScriptedTransport([fakes.response(content="hi")])
        fakes.use(t, prefix="fake")
        c = model.complete(model="fake-1", messages=[Message("user", "x")])
        self.assertEqual(c.message.content, "hi")
        self.assertNotIn("tools", t.requests[0])
        with self.assertRaises(model.UnknownModel):
            model.complete(model="other", messages=[])


class Ask(unittest.TestCase):
    def setUp(self):
        model.clear_routes()
        self.t = fakes.ScriptedTransport([fakes.response(content="ok")] * 3)
        fakes.use(self.t, prefix="fake")

    def test_template_alone_is_the_user_message(self):
        model.ask("Score {n} items for {goal}. Return {{\"scores\": []}}", model="fake",
                  n=3, goal="speed")
        self.assertEqual(self.t.requests[0]["messages"],
                         [{"role": "user",
                           "content": 'Score 3 items for speed. Return {"scores": []}'}])
        self.assertNotIn("tools", self.t.requests[0])

    def test_template_and_text_are_system_and_user(self):
        model.ask("Be terse.", "Summarise this.", model="fake", temperature=0.0)
        r = self.t.requests[0]
        self.assertEqual([m["role"] for m in r["messages"]], ["system", "user"])
        self.assertEqual(r["temperature"], 0.0)

    def test_default_model_is_one_setting(self):
        with unittest.mock.patch.object(model, "DEFAULT_MODEL", "fake-default"):
            model.ask("hello")
        self.assertEqual(self.t.requests[0]["model"], "fake-default")


class Registry(unittest.TestCase):
    def test_definitions_are_sorted_for_the_prompt_cache(self):
        r = ToolRegistry([Tool(n, n, {}, lambda: "") for n in ("zeta", "alpha", "mid")])
        self.assertEqual([d["name"] for d in r.definitions()], ["alpha", "mid", "zeta"])

    def test_errors_are_observations_not_exceptions(self):
        r = echo_registry()
        self.assertTrue(r.execute(ToolCall("1", "ehco", {})).startswith("ERROR: no tool named 'ehco'"))
        self.assertIn("wrong arguments", r.execute(ToolCall("1", "echo", {"nope": 1})))


class NaiveLoop(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_answers_after_tool_use(self):
        fakes.use(fakes.ScriptedTransport([
            fakes.response(calls=[("echo", {"text": "a"})]),
            fakes.response(content="done")]))
        r = agent_v1.Agent("be brief", echo_registry(), "fake").run("go")
        self.assertEqual((r.answer, r.steps, r.stopped_because), ("done", 2, "answered"))
        self.assertEqual(r.messages[3].content, "echo: a")

    def test_step_budget_is_enforced_by_the_loop(self):
        fakes.use(fakes.ScriptedTransport(
            [fakes.response(calls=[("echo", {"text": str(i)})]) for i in range(5)]))
        r = agent_v1.Agent("x", echo_registry(), "fake", max_steps=5).run("go")
        self.assertEqual((r.answer, r.steps, r.stopped_because), (None, 5, "budget"))


class HardenedLoop(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_finish_tool_is_the_exit_event(self):
        fakes.use(fakes.ScriptedTransport([fakes.response(calls=[("finish", {"answer": "42"})])]))
        r = Agent("x", echo_registry(), "fake").run("go")
        self.assertEqual((r.answer, r.stopped_because), ("42", "finished"))
        self.assertEqual([s.kind for s in r.trace.spans], ["model", "tool"])

    def test_repeated_identical_calls_are_named_then_stopped(self):
        same = lambda _: fakes.response(calls=[("echo", {"text": "same"})])
        fakes.use(fakes.ScriptedTransport([same] * 10))
        r = Agent("x", echo_registry(), "fake").run("go")
        self.assertEqual(r.stopped_because, "loop")
        self.assertEqual(r.steps, 4)                    # 1 real call + 3 repeats
        self.assertTrue(r.messages[5].content.startswith("REPEAT"))

    def test_fingerprint_ignores_key_order_and_call_id(self):
        a = ToolCall("1", "s", {"a": 1, "b": 2})
        b = ToolCall("2", "s", {"b": 2, "a": 1})
        self.assertEqual(call_fingerprint(a), call_fingerprint(b))

    def test_budget_names_which_budget_fired(self):
        fakes.use(fakes.ScriptedTransport(
            [fakes.response(calls=[("echo", {"text": str(i)})], usage=(150_000, 10))
             for i in range(5)]))
        r = Agent("x", echo_registry(), "fake").run("go")
        self.assertEqual(r.stopped_because, "budget")
        self.assertTrue(r.detail.startswith("token budget"))

    def test_provider_error_keeps_the_trace(self):
        def boom(_):
            raise ConnectionError("reset")
        fakes.use(fakes.ScriptedTransport([fakes.response(calls=[("echo", {"text": "a"})]), boom]))
        r = Agent("x", echo_registry(), "fake").run("go")
        self.assertEqual(r.stopped_because, "error")
        self.assertEqual(len(r.trace.spans), 3)
        self.assertIn("ConnectionError", r.trace.spans[-1].error)


class OverflowGuard(unittest.TestCase):
    def conversation(self, turns: int, size: int = 4000):
        msgs = [Message("system", "s"), Message("user", "task")]
        for i in range(turns):
            msgs.append(Message("assistant", None, [ToolCall(f"c{i}", "read", {"i": i})]))
            msgs.append(Message("tool", "x" * size, tool_call_id=f"c{i}"))
        return msgs

    def test_fits_and_never_orphans_a_tool_result(self):
        msgs = self.conversation(20)
        fitted, dropped = fit_to_window(msgs, 10_000)
        self.assertLessEqual(estimate_tokens(fitted), 10_000)
        self.assertGreater(dropped, 0)
        self.assertEqual(fitted[:2], msgs[:2])
        self.assertIn("removed to fit", fitted[2].content)
        call_ids = {c.id for m in fitted for c in m.tool_calls}
        for m in fitted:
            if m.role == "tool":
                self.assertIn(m.tool_call_id, call_ids)

    def test_untouched_when_it_fits(self):
        msgs = self.conversation(2, 10)
        self.assertEqual(fit_to_window(msgs, 10_000), (msgs, 0))


class OrdersFixture(unittest.TestCase):
    """The Chapter 11 investigation, end to end, against the fixture repo."""

    def setUp(self):
        model.clear_routes()

    def test_the_planted_defect_is_real(self):
        import importlib, sys
        sys.path.insert(0, str(ORDERS_SERVICE))
        try:
            from datetime import date
            cust = importlib.import_module("models.customer")
            order = importlib.import_module("models.order")
            api = importlib.import_module("api.orders")
            home = cust.Address("1 Rue X", None, "Lyon", "69001", "FR")
            cust.add_customer(cust.Customer("c9", "B", "b@x", home))      # no billing
            order.add_order(order.Order("o9", "c9", date(2026, 3, 1)))
            self.assertEqual(api.handle_get_order("o9")[0], 500)
        finally:
            sys.path.remove(str(ORDERS_SERVICE))
            for m in [m for m in sys.modules if m.split(".")[0] in ("models", "api", "util")]:
                del sys.modules[m]

    def test_scripted_investigation_finds_it(self):
        fakes.use(fakes.PolicyTransport(orders_debugger))
        r = Agent("Find the cause.", make_registry(ORDERS_SERVICE), "fake").run(
            "The /orders endpoint returns 500 when the customer has no billing address.")
        self.assertEqual(r.stopped_because, "finished")
        self.assertIn("util/addr.py:format_address", r.answer)
        self.assertEqual(r.steps, 7)

    def test_unhelpful_error_versus_structured_error(self):
        plain = make_registry(ORDERS_SERVICE)
        helpful = make_registry(ORDERS_SERVICE, helpful_errors=True)
        call = ToolCall("1", "read_file", {"path": "api/oders.py"})
        self.assertIn("FileNotFoundError", plain.execute(call))
        out = helpful.execute(call)
        self.assertTrue(out.startswith("ERROR read_file failed\nCAUSE no file at 'api/oders.py'"))
        self.assertIn("api/orders.py", out)

    def test_narrow_search_refuses_a_shrug(self):
        reg = make_registry(ORDERS_SERVICE, narrow_search=True, max_matches=5)
        out = reg.execute(ToolCall("1", "search", {"pattern": "order"}))
        self.assertIn("too many to show", out)

    def test_paths_cannot_escape_the_repository(self):
        out = make_registry(ORDERS_SERVICE).execute(
            ToolCall("1", "read_file", {"path": "../../ref/model.py"}))
        self.assertIn("PermissionError", out)


if __name__ == "__main__":
    unittest.main()
