"""Chapter 104: deploying and operating. The manifest's promises, the chaos
script and its verifier (run in process against the platform, workers
killed mid-commit), the worker canary, and the autoscaler's arithmetic."""
import asyncio
import random
import re
import subprocess
import sys
import unittest

from tests._path import BOOK, COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from agentplatform.deploy import autoscale, canary, verify
    from agentplatform.gateway.fake import Answer
    from tests.test_ch98 import World, c, pager_spec, platform

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
DEPLOY = COMPANION / "agentplatform" / "deploy"
CHAPTER = next((BOOK / "manuscript").glob("ch104_*.md")).read_text()


def run(coro):
    return asyncio.run(coro)


@SKIP
class Manifests(unittest.TestCase):
    def setUp(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is not installed")
        self.docs = list(yaml.safe_load_all((DEPLOY / "kernel-worker-urgent.yaml").read_text()))

    def test_the_printed_excerpt_is_the_file(self):
        import yaml
        printed = re.search(r"```yaml\n(.*?)```", CHAPTER, re.S).group(1)
        self.assertEqual(list(yaml.safe_load_all(printed)), self.docs[:2])

    def test_what_the_manifest_promises(self):
        dep, pdb = self.docs[0], self.docs[1]
        spec = dep["spec"]
        self.assertEqual(spec["strategy"]["rollingUpdate"]["maxUnavailable"], 0)   # never fewer
        self.assertLess(pdb["spec"]["minAvailable"], spec["replicas"])             # drains can proceed
        pod = spec["template"]["spec"]
        self.assertGreaterEqual(pod["terminationGracePeriodSeconds"], 60 + 60)     # step p99 + release
        self.assertIn("@sha256:", pod["containers"][0]["image"])                   # pinned
        self.assertEqual(pod["containers"][0]["resources"]["requests"]["memory"],
                         pod["containers"][0]["resources"]["limits"]["memory"])
        self.assertEqual(pod["topologySpreadConstraints"][0]["topologyKey"],
                         "topology.kubernetes.io/zone")


@SKIP
class Chaos(unittest.TestCase):
    def test_the_printed_script_is_the_file_and_parses(self):
        printed = re.search(r"```bash\n(.*?)```", CHAPTER, re.S).group(1)
        self.assertEqual((DEPLOY / "chaos" / "worker-kill.sh").read_text(), printed)
        subprocess.run(["bash", "-n", str(DEPLOY / "chaos" / "worker-kill.sh")], check=True)

    def test_workers_killed_mid_commit_leave_no_lost_step_and_no_duplicate(self):
        world = World()
        P = platform(world)
        P.g.providers.answer("a-large-2026-06-01", Answer(text="Done."))
        rng = random.Random(104)
        real = P.store.checkpoint
        commits = [0]

        async def dying(*a, **kw):
            commits[0] += 1
            if rng.random() < 0.3:                       # a third of commits: the worker dies
                P.store.kill_at = rng.choice(["after_fence", "after_events", "after_effects",
                                              "before_commit"])
            return await real(*a, **kw)
        P.store.checkpoint = dying
        script = [Answer(text="", tool_calls=[c(f"p{i}", "chat.post_incident_summary",
                                                channel=f"inc-{i}", text="summary")])
                  for i in range(10)]

        async def go():
            for i in range(10):
                P.g.providers.script("a-large-2026-06-01", script[i], Answer(text="Done."))
                await P.submit(pager_spec(f"r{i}"))
            for _ in range(30):                          # restart the dead, as the cluster does
                await P.drain(workers=3, timeout=0.5)
                if all(m in verify.TERMINAL for _, m, _ in P.store.runs()):
                    break
                P.store._x("UPDATE runs SET worker_id=NULL")
                for rid, m, _ in P.store.runs():
                    if m not in verify.TERMINAL and m != "awaiting_approval":
                        P.store._enqueue_once(rid, "urgent", 0, 0)
        run(go())
        problems = verify.check(P.store.db, [f"r{i}" for i in range(10)], world=world.done,
                                max_resume_p99=30)
        self.assertEqual(problems, [])
        self.assertGreater(commits[0], 10)


def runs(product, workers, fail_p, n, rng):
    return [{"product": product, "worker": rng.choice(sorted(workers)),
             "failure_rate": 1.0 if rng.random() < fail_p else 0.0,
             "cost_per_run": rng.gauss(0.30, 0.03), "step_latency_s": rng.gauss(4.5, 0.5)}
            for _ in range(n)]


@SKIP
class WorkerCanary(unittest.TestCase):
    def setUp(self):
        self.fleet = canary.WorkerFleet("k-41", {"k-42": {"w1"}, "k-41": {f"w{i}" for i in range(2, 12)}})
        canary.STARTED.clear()
        canary.NOW[0] = 0.0

    def metrics(self, fail_canary, overhead=90.0, rng=None):
        rng = rng or random.Random(1)
        m = canary.Metrics()
        for p in ("pager", "ask"):
            m.runs += runs(p, {"w1"}, fail_canary, 400, rng)
            m.runs += runs(p, {f"w{i}" for i in range(2, 12)}, 0.10, 2000, rng)
        m.overheads = {w: [overhead] * 50 for w in self.fleet.running("k-42")} | {
            w: [90.0] * 50 for w in self.fleet.running("k-41")}
        return m

    def test_a_breached_guardrail_rolls_back(self):
        d = canary.platform_canary_tick("k-42", self.fleet, self.metrics(0.20), ["pager", "ask"], 0)
        self.assertEqual((d.action, d.detail), ("rollback", "pager: failure_rate"))

    def test_overhead_over_budget_rolls_back(self):
        d = canary.platform_canary_tick("k-42", self.fleet, self.metrics(0.10, overhead=210.0),
                                        ["pager", "ask"], 0)
        self.assertEqual(d.detail, "platform overhead over budget")

    def test_hold_then_advance_after_a_day(self):
        m = self.metrics(0.10)
        self.assertEqual(canary.platform_canary_tick("k-42", self.fleet, m, ["pager"], 0).action,
                         "hold")
        canary.NOW[0] = 25 * 3600
        d = canary.platform_canary_tick("k-42", self.fleet, m, ["pager"], 0)
        self.assertEqual((d.action, d.fraction), ("advance", 0.25))


@SKIP
class Autoscaling(unittest.TestCase):
    def test_section_104_2_arithmetic(self):
        self.assertAlmostEqual(25 * 4.5, 112.5)                        # "about 113" in progress
        self.assertEqual(autoscale.workers_needed(25, 4.5, headroom=0.0), 15)
        self.assertEqual(autoscale.workers_needed(25, 4.5), 18)

    def test_signals(self):
        S = autoscale.ClassSignals
        self.assertEqual(autoscale.decide("urgent", S(1, 3.0, 0.9, 0, 0)), "scale_up_urgent")
        self.assertEqual(autoscale.decide("batch", S(10, 20, 0.9, 0, 45)), "scale_up")
        self.assertEqual(autoscale.decide("batch", S(0, 0, 0.3, 700, 0)), "scale_down")
        self.assertEqual(autoscale.decide("batch", S(0, 0, 0.3, 100, 0)), "hold")


if __name__ == "__main__":
    unittest.main()
