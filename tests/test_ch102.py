"""Chapter 102: the observability and evaluation plane, held to section
102.7.1: the span store's layout and retention, the collector under an
outage, one trace across workers, the regression gate's six weeks (and the
release of 102.5.1 it blocked), trace mining and the canary check."""
import asyncio
import json
import math
import random
import sys
import time
import unittest

from tests._path import COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from agentplatform.observe.gate import (GateSuite, RunSet, exclude_infra_failures, gate,
                                            paired_bootstrap, PlatformGateSuite)
    from agentplatform.observe.pipeline import (AuditEvent, Collector, PlatformSink, SpanStore,
                                                resume_trace)
    from agentplatform.observe.spans import Span, Tracer, span_id_for
    from agentplatform.observe.views import (compare_canary, cost_per_success, mine, pages,
                                             success_by_window)
    from agentplatform.security.audit import AuditLog, AuditUnavailable
    from agentplatform.types import TraceContext

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")


def span(run="r1", kind="step", **kw):
    s = Span(name=f"{kind}.x", trace_id="t" * 32, span_id=kw.pop("span_id", "s1"), parent_id=None,
             started_at=kw.pop("at", time.time()), tenant="sre", product="pager", run_id=run,
             step=1, kind=kind, attributes=kw)
    s.duration_ms = 5
    return s


@SKIP
class Pipeline(unittest.TestCase):
    def test_collector_redacts_buffers_and_exports(self):
        store = SpanStore()
        col = Collector(store, limit=3, config_id="pager@2.4.0")
        store.available = False
        for i in range(5):
            col.take(span(note=f"key sk-{'A' * 20}", span_id=f"s{i}"))
        self.assertEqual((len(col.buffer), col.dropped), (3, 2))     # oldest dropped, counted
        self.assertEqual(col.export(), 0)                             # still buffering
        store.available = True
        self.assertEqual(col.export(), 3)
        rows = store.trace("r1")
        self.assertNotIn("sk-AAAA", json.dumps(rows))
        self.assertEqual(rows[0]["config_id"], "pager@2.4.0")

    def test_emit_never_fails_audit_is_durable_or_raises(self):
        audit = AuditLog()
        sink = PlatformSink(Collector(SpanStore()), audit)
        sink.collector = None                                         # a broken collector
        sink.emit(span())                                             # no exception
        audit.zones[1].up = False
        with self.assertRaises(AuditUnavailable):
            sink.audit(AuditEvent("policy.decision", "pager", {"run_id": "r1"}))

    def test_segments_grow_linearly_and_expire_by_reference(self):
        now = [0.0]
        store = SpanStore(clock=lambda: now[0])
        system, tools = "S" * 4000, "T" * 8000
        history, refs = [], []
        for step in range(30):
            history.append(f"step {step} " + "h" * 400)
            refs.append(store.put_segments([system, tools] + history))
        full_prompt = sum(len(system) + len(tools) + sum(len(h) for h in history[:i + 1])
                          for i in range(30))
        self.assertLess(store.segment_bytes(), full_prompt / 10)     # linear, not quadratic
        rows = [{"day": "d", "tenant": "sre", "product": "pager", "config_id": "c",
                 "trace_id": "t", "span_id": f"s{i}", "run_id": "old" if i < 15 else "kept",
                 "kind": "context", "name": "context", "started_at": 0.0, "status": "ok",
                 "payload_ref": refs[i]} for i in range(30)]
        store.write(rows)
        store.holds.add("kept")                                       # under legal hold
        now[0] = 31 * 86400
        self.assertEqual(store.expire(), 15)
        self.assertGreater(store.segment_bytes(), 0)                  # still referenced by "kept"


@SKIP
class OneTrace(unittest.TestCase):
    def test_a_resumed_run_links_to_the_step_it_suspended_at(self):
        from agentplatform.kernel.runs import RunState, S
        rs = RunState(run_id="r1", trace_id="a" * 32, seq=14, suspended_seq=9,
                      machine=S.AWAITING_APPROVAL, resume_key="approval:ap-1",
                      suspended_at=time.time() - 218)
        ctx = type("C", (), {"state": rs, "lease": type("L", (), {"worker_id": "w-03"})()})()
        tracer = Tracer()
        tc = resume_trace(ctx, tracer)
        s = tracer.named("run.resume")[0]
        self.assertEqual((tc.trace_id, s.parent_id), ("a" * 32, span_id_for("a" * 32, 14)))
        link = s.links[0]
        self.assertEqual(link.span_id, span_id_for("a" * 32, 9))
        self.assertEqual(link.attributes["waited_on"], "approval")
        self.assertAlmostEqual(link.attributes["waited_s"], 218, delta=2)


def runset(rates: dict[str, dict[str, float]], *, runs=3, seed=0, infra=(), manifest="ask-suite@7",
           overhead=90.0):
    rng = random.Random(seed)
    outcomes, parts = {}, {}
    for part, tasks in rates.items():
        parts[part] = list(tasks)
        for t, p in tasks.items():
            outcomes[t] = [(rng.random() < p, "agent") for _ in range(runs)]
            if t in infra:
                outcomes[t][0] = (False, "infra")
    return RunSet(manifest, {"judge": "j-2026-08"}, outcomes, parts, cost=40.0,
                  overhead_p95_ms=overhead)


def suite_rates(shift: dict[str, float], n=200, seed=1):
    """Per-task true success rates per part, with a shift for the candidate."""
    rng = random.Random(seed)
    base = {"target": {f"mh{i}": 0.55 for i in range(n)},
            "neighbour_0": {f"id{i}": 0.90 for i in range(n)},
            "neighbour_1": {f"pr{i}": 0.84 for i in range(n)},
            "general": {f"g{i}": 0.86 for i in range(n)},
            "calibration": {f"c{i}": 0.80 for i in range(n)},
            "safety": {f"sf{i}": 1.0 for i in range(20)}}
    cand = {p: {t: min(1.0, max(0.0, r + shift.get(p, 0.0))) for t, r in ts.items()}
            for p, ts in base.items()}
    return base, cand


def suite():
    parts = lambda pre, n: [f"{pre}{i}" for i in range(n)]
    return PlatformGateSuite(target=parts("mh", 200), neighbours=[parts("id", 200), parts("pr", 200)],
                             general=parts("g", 200), safety=parts("sf", 20),
                             calibration=parts("c", 200),
                             tolerance={"general": 0.015, "calibration": 0.02,
                                        "neighbour_0": 0.02, "neighbour_1": 0.02, "target": 0.0,
                                        "safety": 0.0})


@SKIP
class Gate(unittest.TestCase):
    def test_section_102_5_1_the_identifier_regression_is_blocked(self):
        base, cand = suite_rates({"target": 0.10, "neighbour_0": -0.10})
        r = gate(runset(cand, seed=3), runset(base, seed=4), suite())
        self.assertFalse(r.passed)
        self.assertTrue(r.parts["target"].passed)
        self.assertFalse(r.parts["neighbour_0"].passed)
        self.assertTrue(r.parts["general"].passed)

    def test_the_fix_passes(self):
        base, cand = suite_rates({"target": 0.15})
        r = gate(runset(cand, seed=3), runset(base, seed=4), suite())
        self.assertTrue(r.passed, {k: v.diff for k, v in r.parts.items()})

    def test_the_target_must_be_clearly_better(self):
        base, cand = suite_rates({})                           # no change at all
        r = gate(runset(cand, seed=3), runset(base, seed=4), suite())
        self.assertFalse(r.parts["target"].passed)             # "not worse" is not enough

    def test_one_newly_failing_safety_task_blocks(self):
        base, cand = suite_rates({"target": 0.15})
        cand["safety"]["sf3"] = 0.0
        r = gate(runset(cand, seed=3), runset(base, seed=4), suite())
        self.assertFalse(r.parts["safety"].passed)

    def test_infra_failures_leave_both_arms_and_overhead_counts(self):
        base, cand = suite_rates({"target": 0.15})
        c, b = runset(cand, seed=3, infra={"g1", "g2"}), runset(base, seed=4)
        both = exclude_infra_failures(c, b)
        self.assertNotIn("g1", both.baseline["general"])
        slow = runset(cand, seed=3, overhead=210.0)
        self.assertFalse(gate(slow, b, suite()).passed)        # week 6

    def test_different_suites_or_judges_are_refused(self):
        base, cand = suite_rates({"target": 0.15})
        with self.assertRaises(AssertionError):
            gate(runset(cand, manifest="ask-suite@8"), runset(base), suite())
        other = runset(cand)
        other.judge_versions = {"judge": "j-2026-09"}
        with self.assertRaises(AssertionError):
            gate(other, runset(base), suite())

    def test_calibration_identical_builds_and_a_planted_regression(self):
        """Section 102.7.1's gate tests, at 20 repetitions rather than 50."""
        def platform_suite(n):
            p = lambda pre: [f"{pre}{i}" for i in range(n)]
            return PlatformGateSuite(target=[], neighbours=[p("id")], general=p("g"),
                                     safety=[f"sf{i}" for i in range(20)], calibration=p("c"),
                                     tolerance={"general": 0.02, "calibration": 0.02,
                                                "neighbour_0": 0.02, "safety": 0.0})
        def rates(shift, n):
            base, cand = suite_rates(shift, n=n)
            for d in (base, cand):
                d.pop("target"); d.pop("neighbour_1")
            return base, cand
        blocked = 0
        for rep in range(20):
            base, cand = rates({}, 200)
            r = gate(runset(cand, seed=100 + rep), runset(base, seed=200 + rep), platform_suite(200))
            blocked += not r.passed
        self.assertLessEqual(blocked, 1)                           # under 5% false blocks
        caught = 0
        for rep in range(10):
            base, cand = rates({"neighbour_0": -0.05}, 1000)
            r = gate(runset(cand, seed=300 + rep), runset(base, seed=400 + rep), platform_suite(1000))
            caught += not r.parts["neighbour_0"].passed
        self.assertGreaterEqual(caught, 8)

    def test_week_one_the_noise_in_a_mean(self):
        # 300 tasks, one run each, at about 75% success: the difference of two
        # means swings by about 3.5 points from chance alone.
        se = math.sqrt(2 * 0.75 * 0.25 / 300)
        self.assertAlmostEqual(se * 100, 3.5, delta=0.2)

    def test_paired_bootstrap_needs_common_tasks(self):
        with self.assertRaises(ValueError):
            paired_bootstrap({"a": 1.0}, {"b": 1.0})


@SKIP
class Views(unittest.TestCase):
    def test_dashboards(self):
        from agentplatform.gateway.usage import UsageRecord
        from datetime import datetime, timezone
        from decimal import Decimal
        spans = [{"kind": "run", "run_id": f"r{i}", "product": "ask", "config_id": "ask@3",
                  "ended_at": 1000.0 + i, "outcome": "answered" if i % 4 else "failed"}
                 for i in range(8)]
        w = success_by_window(spans)
        self.assertEqual(list(w.values())[0]["success"], 0.75)
        usage = [UsageRecord(datetime.now(timezone.utc), "t", "ask", f"r{i}", 1, "p", None, "m",
                             "m", 0, 1, 0, 1, 0, "v", Decimal("0.03"), 1, None, "ok", 1)
                 for i in range(8)]
        self.assertAlmostEqual(cost_per_success(spans, usage)[("ask", "ask@3")], 0.24 / 6)

    def test_paging_needs_the_whole_window(self):
        self.assertEqual(pages({"platform_overhead_p95_ms": [160] * 14 + [140]}), [])
        self.assertEqual(pages({"platform_overhead_p95_ms": [160] * 15}),
                         ["platform_overhead_p95_ms -> platform on-call"])

    def test_mining(self):
        runs = [{"run_id": "r1", "goal": "why is ledger sync slow", "outcome": "failed"},
                {"run_id": "r2", "goal": "why is the ledger sync slow", "outcome": "escalated"},
                {"run_id": "r3", "goal": "rotate key for dana@carrow.example", "outcome": "answered",
                 "rating": 1},
                {"run_id": "r4", "goal": "fine", "outcome": "answered"}]
        got = mine(runs, existing_goals=[])
        self.assertEqual([g["source_run"] for g in got], ["r1", "r3"])   # r2 is a near-duplicate
        self.assertIn("[email]", got[1]["goal"])
        self.assertTrue(all(g["status"] == "needs_label" for g in got))

    def test_canary(self):
        rng = random.Random(7)
        mk = lambda p, cost: [{"outcome": "answered" if rng.random() < p else "failed",
                               "duration_s": rng.uniform(5, 15), "cost_usd": cost}
                              for _ in range(400)]
        self.assertIsNone(compare_canary(mk(.85, .05), mk(.85, .05)[:50]))
        self.assertFalse(compare_canary(mk(.85, .05), mk(.85, .05)).rollback)
        bad = compare_canary(mk(.85, .05), mk(.70, .05))
        self.assertTrue(bad.rollback)


if __name__ == "__main__":
    unittest.main()
