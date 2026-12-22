"""Appendix B: the one run it prints ends the way it is printed."""
import importlib.util
import re
import unittest

from tests import _path  # noqa: F401
from tests._path import BOOK, COMPANION
import model

spec = importlib.util.spec_from_file_location("appB_one_run",
                                              COMPANION / "scripts" / "appB_one_run.py")
appB = importlib.util.module_from_spec(spec)
spec.loader.exec_module(appB)


class OneRun(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_the_run_ends_as_the_appendix_prints_it(self):
        result = appB.one_run()
        self.assertEqual(result["ledger after the crash"], "create_refund: intent")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["far side"], "create_refund x1, send_email x1, add_note x1")
        self.assertEqual(result["invariants broken"], 0)
        self.assertTrue(result["log folds to the state"])

        appendix = next((BOOK / "manuscript").glob("appB_*.md")).read_text(encoding="utf-8")
        printed = re.search(r"^```text\n(ledger after the crash.*?)^```", appendix, re.S | re.M)
        self.assertIsNotNone(printed, "Appendix B no longer prints the run's output")
        now = "".join(f"{what:<24} {value}\n" for what, value in result.items())
        self.assertEqual(printed.group(1), now)


if __name__ == "__main__":
    unittest.main()
