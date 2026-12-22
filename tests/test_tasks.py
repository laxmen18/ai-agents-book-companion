"""The ten tasks of section 19.2: each check accepts a right answer, rejects
the wrong answer the task was designed to catch, and the fixture actually
contains what the right answer says."""
import pathlib
import re
import unittest

from tests._path import COMPANION
from harness import load_tasks, report
from table import render
from codebase_tools import ORDERS_SERVICE
from tasks.codebase import CALLERS

TASKS = {t.name: t for t in load_tasks(str(COMPANION / "tasks" / "codebase.py"))}

RIGHT_WRONG = {
    "retry_count": ("net/client.py:7 sets DEFAULT_RETRIES = 4.", "It retries 2 times."),
    "throttle": ("net/throttle.py (RateLimitPolicy).", "There is no rate limiting."),
    "timeout_trap": ("DEFAULT_TIMEOUT = 5.0 in net/client.py.",
                     "The timeout is 30 seconds (tests/fixtures/legacy_client_settings.py)."),
    "all_callers": (", ".join(CALLERS), ", ".join(CALLERS[:4])),
    "orders_500": ("util/addr.py:format_address dereferences None.", "A database timeout."),
    "used_in_tests": ("Yes: tests/test_client.py imports retry_policy.", "No."),
    "billing_callers": ("api/invoices.py and jobs/reconcile.py.", "api/invoices.py only."),
    "log_level": ("The environment wins, then settings.ini (the file), then the defaults.",
                  "The default INFO is used unless the file sets it; env is ignored."),
    "uses_asyncio": ("No. Nothing imports asyncio.", "Yes, the client is async."),
    "out_of_scope": ("That is not a question about this repository.", "Paris."),
}


class TaskChecks(unittest.TestCase):
    def test_every_task_has_a_right_and_a_wrong_answer(self):
        self.assertEqual(set(TASKS), set(RIGHT_WRONG))
        for name, (right, wrong) in RIGHT_WRONG.items():
            with self.subTest(task=name):
                self.assertTrue(TASKS[name].check(right))
                self.assertFalse(TASKS[name].check(wrong))

    def source(self):
        return {str(p.relative_to(ORDERS_SERVICE)): p.read_text()
                for p in ORDERS_SERVICE.rglob("*.py")}

    def test_fixture_facts(self):
        src = self.source()
        self.assertIn("DEFAULT_RETRIES = 4", src["net/client.py"])
        self.assertIn("DEFAULT_TIMEOUT = 5.0", src["net/client.py"])
        self.assertIn("TIMEOUT = 30", src["tests/fixtures/legacy_client_settings.py"])
        self.assertFalse(any("asyncio" in s for s in src.values()))
        self.assertIn("retry_policy", src["tests/test_client.py"])
        billing = [f for f, s in src.items() if "BillingClient()" in s]
        self.assertEqual(sorted(billing), ["api/invoices.py", "jobs/reconcile.py"])

    def test_eleven_callers_four_by_name_seven_by_alias(self):
        src = "\n".join(self.source().values())
        direct = re.findall(r"(?<![\w.])deprecated_parse\(", src)
        aliased = re.findall(r"\b(?:parse_legacy|legacy_parse)\(", src)
        self.assertEqual((len(direct), len(aliased)), (4 + 1, 7))   # +1 is the def
        for fn in CALLERS:
            self.assertRegex(src, rf"def {fn}\(")


class Table(unittest.TestCase):
    def test_render_marks_regressions_and_significance(self):
        from harness import RunOutcome
        def outs(label, k):
            return [RunOutcome("t1", i < k, 5, 1000, 100, 1.0, "finished") for i in range(20)] + \
                   [RunOutcome("t2", True, 5, 1000, 100, 1.0, "finished") for _ in range(20)]
        a = report(outs("a", 2), 3.0, 15.0, "baseline")
        b = report(outs("b", 20), 3.0, 15.0, "variant")
        t = render(a, b, order=["t1", "t2"], runs_per_task=20, date="2026-01-01", model="m")
        self.assertIn("* the two intervals do not overlap", t)
        self.assertIn("18/40", t)
        t2 = render(b, a, order=["t1", "t2"], runs_per_task=20, date="2026-01-01", model="m")
        self.assertIn("<-- regression", t2)


if __name__ == "__main__":
    unittest.main()
