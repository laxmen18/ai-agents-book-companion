"""Chapter 30: budgets, selection, compression, the assembler, and the
assembler wired into the Chapter 18 machine."""
import unittest

from tests import _path  # noqa: F401
import model
import fakes
from model import Message, ToolCall
from machine import RunState, S, drive, rebuild, LocalContext
from context import (ContextBudget, ContextOverflow, Candidate, select_greedy, budget_for,
                     PrefixWatcher, make_assembler, compress, expand, count_tokens,
                     RESERVE, AssembledContext, assert_fits)
from codebase_tools import make_registry, ORDERS_SERVICE
from policies import orders_debugger, from_transcript

TASK = "The /orders endpoint returns 500 when the customer has no billing address. Find the cause."


def long_run(turns: int, size: int = 6000) -> RunState:
    msgs = [Message("system", "You are the codebase agent."), Message("user", TASK)]
    for i in range(1, turns + 1):
        msgs.append(Message("assistant", None, [ToolCall(f"c{i}", "read_file", {"path": f"f{i}.py"})]))
        msgs.append(Message("tool", "\n".join(f"{n}: line {n} of file {i} " + "x" * 40
                                              for n in range(size // 50)), tool_call_id=f"c{i}"))
    return RunState(run_id="r", state=S.AWAITING_MODEL, step=turns, messages=msgs)


class Budgets(unittest.TestCase):
    def test_oversubscription_is_refused_at_construction(self):
        with self.assertRaises(ValueError):
            ContextBudget(window=1000, output_reserve=200, segments={"a": 500, "b": 400})

    def test_the_schedule_fits_at_every_step(self):
        for step in range(0, 80):
            b = budget_for(step, 128_000, RESERVE)          # raises if it does not
            self.assertLessEqual(sum(b.segments.values()), b.assembly_ceiling)


class Selection(unittest.TestCase):
    def cands(self, *sizes):
        return [Candidate(id=str(i), segment="retrieved", text="w " * (2 * t))
                for i, t in enumerate(sizes)]

    def test_orders_by_density_not_by_utility(self):
        big, small = self.cands(1000, 100)
        util = {big.id: 5.0, small.id: 1.0}            # big: 0.005/token, small: 0.01/token
        chosen = select_greedy([big, small], 1050, lambda c, selected: util[c.id])
        self.assertEqual(chosen[0].id, small.id)

    def test_skips_what_does_not_fit_and_keeps_going(self):
        a, b, c = self.cands(80, 500, 60)
        chosen = select_greedy([a, b, c], 200, lambda c, selected: 1.0 * c.tokens)
        self.assertEqual({x.id for x in chosen}, {a.id, c.id})

    def test_equal_scores_do_not_compare_candidates(self):
        pool = self.cands(*([50] * 20))
        chosen = select_greedy(pool, 10_000, lambda c, selected: 1.0)
        self.assertEqual(len(chosen), 20)

    def test_min_density_stops_filling_the_budget(self):
        pool = self.cands(50, 50)
        chosen = select_greedy(pool, 10_000,
                               lambda c, selected: 0.0 if selected else 1.0)
        self.assertEqual(len(chosen), 1)


class Compression(unittest.TestCase):
    def test_recoverable_compression_can_be_expanded(self):
        out = "\n".join(f"api/x.py:{i}: match {i}" for i in range(500))
        small = compress("grep", out, 100)
        self.assertLess(count_tokens(small), count_tokens(out))
        key = small.rsplit('expand("', 1)[1].split('")')[0]
        self.assertEqual(expand(key), out)

    def test_prefix_watcher_names_the_changed_line(self):
        w = PrefixWatcher()
        self.assertIsNone(w.check("a\nb\nc", 1))
        self.assertIsNone(w.check("a\nb\nc", 2))
        msg = w.check("a\nB\nc", 3)
        self.assertIn("line 1", msg)
        self.assertIn("'b'", msg)


class Assembler(unittest.TestCase):
    def test_a_long_run_fits_and_keeps_the_latest_turns(self):
        rs = long_run(40)
        ctx = make_assembler().assemble(rs, window=128_000)
        self.assertLessEqual(ctx.token_count, 128_000 - RESERVE)
        text = ctx.messages[1].content
        self.assertIn("[step 40]", text)                         # newest verbatim
        self.assertIn("Earlier steps, summarised", text)         # oldest compacted
        self.assertIn("step 37: read_file", text)
        self.assertIn("Steps taken: 40.", text)                  # progress state
        dropped = dict(ctx.dropped)
        self.assertIn("digest-1", dropped)                       # compaction is budgeted too
        self.assertIn("Reminder, the task is", text)             # restated last
        self.assertTrue(text.rstrip().endswith(TASK))
        self.assertTrue(ctx.dropped)

    def test_prefix_is_stable_across_steps(self):
        a = make_assembler()
        h = {a.assemble(long_run(n), window=128_000).prefix_hash for n in (3, 10, 25)}
        self.assertEqual(len(h), 1)

    def test_overflow_is_an_error_with_the_breakdown(self):
        ctx = AssembledContext(messages=[], segment_tokens={"identity": 9_000, "task": 5_000},
                               prefix_hash="", dropped=[])
        with self.assertRaises(ContextOverflow) as cm:
            assert_fits(ctx, ContextBudget(window=16_000, output_reserve=4_000,
                                           segments={"identity": 6_000, "task": 5_000}))
        self.assertEqual(cm.exception.per_segment["identity"], 9_000)


class WiredIntoTheMachine(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_same_answer_through_an_assembled_context(self):
        t = fakes.PolicyTransport(from_transcript(lambda m: orders_debugger(m, use_finish=False)))
        fakes.use(t)
        ctx = LocalContext(task=TASK, instructions="Find the cause.",
                           registry=make_registry(ORDERS_SERVICE), model="fake",
                           assembler=make_assembler())
        rs = drive(RunState(run_id="a1"), ctx)
        self.assertEqual(rs.state, S.ANSWERED, rs.note)
        self.assertIn("util/addr.py:format_address", rs.answer)
        # the model saw two messages every time; the record kept everything
        self.assertTrue(all(len(r["messages"]) == 2 for r in t.requests))
        self.assertGreater(len(rs.messages), 12)
        self.assertEqual(rebuild("a1", ctx.log, ctx), rs)


if __name__ == "__main__":
    unittest.main()
