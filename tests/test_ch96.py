"""Chapter 96: the agent file (section 96.7.1) and the contract tests of
section 96.7: every plane's implementation has every method its interface
in section 96.5.1 names, with the same parameters."""
import inspect
import re
import sys
import unittest

from tests._path import BOOK, COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from agentplatform import interfaces
    from agentplatform.sdk import config, yamlish

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")


def printed_yaml(chapter: str) -> str:
    text = next((BOOK / "manuscript").glob(f"ch{chapter}_*.md")).read_text()
    return re.search(r"```yaml\n(.*?)```", text, re.S).group(1)


@SKIP
class AgentFile(unittest.TestCase):
    def test_pagers_file_parses_into_what_the_kernel_reads(self):
        pc = config.parse(printed_yaml("96"))
        cfg = pc.agent_config()
        self.assertEqual((cfg.agent, cfg.release, cfg.tool_version("runbooks.execute_step")),
                         ("pager", "2.4.0", "2"))
        self.assertEqual(pc.routes["evidence_gathering"], "self_hosted/small")
        self.assertEqual((cfg.budgets.run_steps, cfg.budgets.run_wall_clock_s), (60, 900.0))
        self.assertEqual(pc.approval.timeout_s, 600.0)
        self.assertEqual(cfg.tool_names(), tuple(sorted(cfg.tool_names())))

    def test_the_subset_agrees_with_pyyaml_on_the_books_files(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        for ch in ("96", "101"):
            text = printed_yaml(ch)
            self.assertEqual(yamlish.loads(text), yaml.safe_load(text), ch)

    def test_a_product_cannot_decide_what_the_platform_decides(self):
        bad = printed_yaml("96") + "durability: off\n"
        with self.assertRaises(config.ConfigError):
            config.parse(bad)
        unpinned = printed_yaml("96").replace("telemetry.query_metrics@3", "telemetry.query_metrics")
        with self.assertRaises(config.ConfigError):
            config.parse(unpinned)


def _params(fn):
    return [p for p in inspect.signature(fn).parameters if p != "self"]


@SKIP
class Contracts(unittest.TestCase):
    """Section 96.7's contract tests, at the level of names and parameters."""

    def impls(self):
        from agentplatform.gateway.gateway import Gateway
        from agentplatform.kernel.store import PlatformStore
        from agentplatform.memory.plane import MemoryPlaneService
        from agentplatform.observe.pipeline import PlatformSink
        from agentplatform.security.approvals import ApprovalService
        from agentplatform.security.broker import Broker
        from agentplatform.security.policy import Engine
        from agentplatform.tools.plane import ToolPlaneService
        return {interfaces.ModelGateway: Gateway, interfaces.ToolPlane: ToolPlaneService,
                interfaces.MemoryPlane: MemoryPlaneService, interfaces.PolicyEngine: Engine,
                interfaces.CredentialBroker: Broker, interfaces.ApprovalService: ApprovalService,
                interfaces.TraceSink: PlatformSink, interfaces.RunStore: PlatformStore}

    def test_every_interface_method_is_implemented_with_its_parameters(self):
        for proto, impl in self.impls().items():
            for name, member in vars(proto).items():
                if name.startswith("_"):
                    continue
                with self.subTest(interface=proto.__name__, method=name):
                    self.assertTrue(hasattr(impl, name), f"{impl.__name__} lacks {name}")
                    if callable(member):
                        want, got = _params(member), _params(getattr(impl, name))
                        self.assertEqual(got[:len(want)], want)
                        if inspect.iscoroutinefunction(member):
                            self.assertTrue(inspect.iscoroutinefunction(getattr(impl, name))
                                            or inspect.isasyncgenfunction(getattr(impl, name)),
                                            f"{impl.__name__}.{name} must be async")


if __name__ == "__main__":
    unittest.main()
