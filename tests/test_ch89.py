"""Chapter 89: what the chapter says two SDKs do, held to the SDKs.

Skipped without the packages in frameworks/requirements.txt, like test_ch88.
"""
import asyncio
import importlib.util
import sys
import unittest

from tests import _path  # noqa: F401
from tests._path import COMPANION

HAVE = all(importlib.util.find_spec(m) for m in ("agents", "semantic_kernel"))


@unittest.skipUnless(HAVE, "needs frameworks/requirements.txt")
class ProviderSdk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            "ch89_sdks", COMPANION / "frameworks" / "ch89_sdks.py")
        cls.sdk = importlib.util.module_from_spec(spec)
        sys.modules["ch89_sdks"] = cls.sdk
        spec.loader.exec_module(cls.sdk)

    def test_a_tool_built_from_the_registry_and_asked_of_a_policy(self):
        found = asyncio.run(self.sdk.tool_from_a_registry())
        self.assertEqual((found["allowed"], found["refunds"]), ("Done: refund ok", 1))
        self.assertIn("not permitted", found["denied"])
        self.assertEqual(found["refunds after denial"], 1)        # the denial made none
        self.assertTrue(found["decorator over **args"].startswith("UserError"))

    def test_the_sdk_can_pause_for_an_approval_and_resume_from_json(self):
        found = asyncio.run(self.sdk.the_sdks_own_pause())
        self.assertIsNone(found["final output while paused"])
        self.assertEqual(found["waiting on"], ["issue_refund"])
        self.assertEqual(found["refunds while paused"], 0)
        self.assertTrue(found["state is JSON"])
        self.assertEqual((found["after approval"], found["refunds"]), ("Done: refund ok", 1))

    def test_a_guardrail_in_parallel_does_not_stop_the_tool(self):
        """Section 89.1.2 with a number on it."""
        found = asyncio.run(self.sdk.a_guardrail_beside_the_agent())
        self.assertEqual(found["in parallel (the default)"],
                         {"tripped": True, "refunds made first": 1})
        self.assertEqual(found["blocking"], {"tripped": True, "refunds made first": 0})

    def test_traces_go_to_the_provider_unless_told_otherwise(self):
        from agents.tracing import processors
        self.assertIn("api.openai.com", processors.BackendSpanExporter().endpoint)

    def test_a_filter_sees_the_call_before_the_function_does(self):
        found = asyncio.run(self.sdk.a_filter_as_the_policy_hook())
        self.assertEqual(found, {"small": "refund ok", "large": "ERROR not permitted",
                                 "filter saw": 2, "refunds made": 1})

    def test_planners_are_gone_from_the_python_package(self):
        self.assertIsNone(importlib.util.find_spec("semantic_kernel.planners"))


if __name__ == "__main__":
    unittest.main()
