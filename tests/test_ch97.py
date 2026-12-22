"""Chapter 97: the model gateway, held to what the chapter says it does.

Section 97.7.1 names five kinds of test beyond the adapters' own: contract
tests on recorded provider errors, prefix stability, fairness, fallback per
product, and chaos. All five are here, with the accounting of 97.6.
"""
import asyncio
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from tests._path import COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from concurrency import CancelScope, CancelToken
    from agentplatform.interfaces import CallContext
    from agentplatform.gateway import carrow
    from agentplatform.gateway.adapters import ProviderAAdapter, ProviderBAdapter
    from agentplatform.gateway.cache import PrefixMonitor, divergence, segment_hashes
    from agentplatform.gateway.catalogue import price, check_supported
    from agentplatform.gateway.errors import (AllModelsFailed, CapacityTimeout, NoModelAvailable,
                                              PauseRequested, ProviderError, RouteRejected,
                                              Unsupported)
    from agentplatform.gateway.fake import Answer, Fail, FakeProviders, Hang
    from agentplatform.gateway.limiter import (CoordinatorUnavailable, FairShare,
                                               LeaseCoordinator, Limiter, TenantShare)
    from agentplatform.gateway.routing import EvalRecords, Route, RouteTable
    from agentplatform.types import Message, ModelRequest, TraceContext, Usage

FIXTURES = COMPANION / "fixtures" / "gateway_errors.json"


TICKETS = iter(range(10**9))


def ctx(product="pager", hint=None, principal="alice", run="run-1", step=1, ticket=None):
    ticket = ticket or f"t-{next(TICKETS)}"
    return CallContext(tenant=carrow.TENANT[product], product=product, run_id=run, step=step,
                       principal=principal, route_hint=hint, budget_ticket=ticket,
                       trace=TraceContext.new(), cancel_scope=CancelScope(CancelToken()))


def req(text="what changed?", tools=(), **kw):
    msgs = (Message("system", "You are Pager."), Message("user", text))
    return ModelRequest(messages=msgs, tools=tuple(tools), **kw)


TOOLS = [{"name": n, "description": f"{n} tool", "parameters": {"type": "object"}}
         for n in ("telemetry.query_metrics", "deploys.list_recent", "runbooks.search")]


def run(coro):
    return asyncio.run(coro)


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class Contract(unittest.TestCase):
    """Recorded provider error responses, each to its class (section 97.2.2)."""

    def test_every_recorded_error_maps_to_its_class(self):
        cases = json.loads(FIXTURES.read_text())
        adapters = {"provider_a": ProviderAAdapter(None), "provider_b": ProviderBAdapter(None)}
        seen = set()
        for c in cases:
            err = adapters[c["provider"]].classify(c["status"],
                                                   {k.lower(): v for k, v in c["headers"].items()},
                                                   json.dumps(c["body"]).encode())
            self.assertEqual(err.error_class, c["class"], c["name"])
            if "retry_after" in c:
                self.assertEqual(err.retry_after, c["retry_after"], c["name"])
            seen.add((c["provider"], c["class"]))
        for p in adapters:                    # every class has a recording for both providers
            for cls in ("rate_limited", "overloaded", "server_error", "invalid_request",
                        "content_refused", "auth", "timeout"):
                if (p, cls) in seen or cls == "content_refused" and p == "provider_a":
                    continue
                self.fail(f"no recorded {cls} for {p}")

    def test_provider_a_refusal_arrives_as_a_200(self):
        g = carrow.build()
        g.providers.script("a-large-2026-06-01", Answer(refuse=True))
        with self.assertRaises(ProviderError) as e:
            run(g.gateway.complete(req(), ctx()))
        self.assertEqual(e.exception.error_class, "content_refused")

    def test_unsupported_feature_fails_in_the_gateway(self):
        g = carrow.build()
        with self.assertRaises(Unsupported):
            check_supported(req(tools=TOOLS, parallel_tools=True), g.catalogue[carrow.SMALL])
        self.assertEqual(g.providers.calls(), [])


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class RetriesAndFallback(unittest.TestCase):

    def test_server_error_is_retried_once_then_falls_back(self):
        g = carrow.build()
        g.limiter.retry_ratio = 10                     # this test is about the per-call policy
        g.providers.script("a-large-2026-06-01", Fail(500), Fail(500))
        resp = run(g.gateway.complete(req(), ctx("ask")))
        self.assertEqual([m for m, _ in g.providers.sent],
                         ["a-large-2026-06-01", "a-large-2026-06-01", "b-large-2026-04-30"])
        self.assertEqual((resp.model_id, resp.served_by, resp.fallback_depth),
                         (carrow.B_LARGE, "b-large-2026-04-30", 1))
        rec, = g.usage.records()
        self.assertEqual((rec.served_by, rec.fallback_depth), ("b-large-2026-04-30", 1))
        self.assertTrue(any(name == "fallback" for s in g.tracer.named("gateway.complete")
                            for name, _ in s.events))

    def test_invalid_request_and_refusal_pass_through_unchanged(self):
        for fail, cls in ((Fail(400, "invalid_request_error", message="prompt is too long"),
                           "invalid_request"),):
            g = carrow.build()
            g.providers.script("a-large-2026-06-01", fail)
            with self.assertRaises(ProviderError) as e:
                run(g.gateway.complete(req(), ctx()))
            self.assertEqual(e.exception.error_class, cls)
            self.assertEqual(len(g.providers.sent), 1)          # no retry, no fallback
        g = carrow.build()
        g.providers.script("b-large-2026-04-30", Fail(400, "content_policy_violation"))
        g.health.force_open(g.catalogue[carrow.A_LARGE])
        with self.assertRaises(ProviderError) as e:
            run(g.gateway.complete(req(), ctx("ask")))
        self.assertEqual(e.exception.error_class, "content_refused")
        self.assertEqual(len(g.providers.sent), 1)              # a refusal is not a reason to shop

    def test_auth_falls_back_and_pages(self):
        g = carrow.build()
        g.providers.script("a-large-2026-06-01", Fail(401, "authentication_error"))
        resp = run(g.gateway.complete(req(), ctx("pager")))
        self.assertEqual(resp.model_id, carrow.B_LARGE)
        self.assertEqual(len(g.pages), 1)
        self.assertTrue(g.health.circuit_open("provider_a", "a-large-2026-06-01"))

    def test_rate_limited_waits_the_indicated_delay(self):
        g = carrow.build()
        g.limiter.retry_ratio = 10
        g.providers.script("a-large-2026-06-01", Fail(429, retry_after=0.05))
        t0 = asyncio.run(_timed(g.gateway.complete(req(), ctx())))
        self.assertGreaterEqual(t0, 0.05)
        self.assertEqual(len(g.providers.sent), 2)
        self.assertEqual(g.providers.sent[1][0], "a-large-2026-06-01")   # same model, no fallback

    def test_a_wait_past_the_deadline_falls_back_at_once(self):
        g = carrow.build()
        g.limiter.retry_ratio = 10
        g.providers.script("a-large-2026-06-01", Fail(429, retry_after=600))
        resp = run(g.gateway.complete(req(), ctx("pager")))        # 20 s deadline
        self.assertEqual(resp.model_id, carrow.B_LARGE)

    def test_one_deadline_spans_retries_and_fallbacks(self):
        g = carrow.build()
        g.providers.script("a-large-2026-06-01", Hang())
        g.providers.script("b-large-2026-04-30", Hang())
        # Ask's route deadline is 10 s; shrink it to keep the test quick.
        route = g.gateway.routes.get("ask", None)
        g.gateway.routes._routes[("ask", None)] = Route(route.hint, route.chain, "error",
                                                         frozenset(), 0.3)
        t = asyncio.run(_timed(_expect(g.gateway.complete(req(), ctx("ask")), AllModelsFailed)))
        self.assertLess(t, 1.0)

    def test_refund_on_retryable_failure(self):
        g = carrow.build()
        g.limiter.retry_ratio = 10
        g.providers.script("a-large-2026-06-01", Fail(500), Fail(500))
        run(g.gateway.complete(req(), ctx("ask")))
        served = g.limiter._served("a-large-2026-06-01")
        self.assertEqual(served.get("devprod-ask", 0), 0)       # two acquisitions, two refunds


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class RetryBudget(unittest.TestCase):

    def test_retries_never_exceed_a_tenth_of_first_attempts(self):
        g = carrow.build()
        g.providers.health("b-large-2026-04-30", 0.0)
        g.providers.health("a-large-2026-06-01", 1.0, Fail(529, "overloaded_error"))
        g.health.threshold = 2.0                                # keep the breaker out of it

        async def storm():
            await asyncio.gather(*(g.gateway.complete(req(), ctx("ask", run=f"r{i}"))
                                   for i in range(100)), return_exceptions=True)
        run(storm())
        sent_a = len(g.providers.calls("a-large-2026-06-01"))
        self.assertLessEqual(sent_a, 110)                       # the multiplier is capped at 1.1
        self.assertGreater(g.limiter.refused_retries, 0)


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class FallbackPerProduct(unittest.TestCase):
    """Section 97.3.1's table, with provider A's large model unhealthy."""

    def setUp(self):
        self.g = carrow.build()
        self.g.health.force_open(self.g.catalogue[carrow.A_LARGE])

    def test_maintainer_reads_fall_back_and_edits_pause(self):
        resp = run(self.g.gateway.complete(req(), ctx("maintainer", hint="search")))
        self.assertEqual(resp.model_id, carrow.B_LARGE)
        with self.assertRaises(PauseRequested):
            run(self.g.gateway.complete(req(), ctx("maintainer", hint="edit")))

    def test_ask_and_pager_fall_back_immediately(self):
        for product in ("ask", "pager"):
            resp = run(self.g.gateway.complete(req(), ctx(product)))
            self.assertEqual((resp.model_id, resp.fallback_depth), (carrow.B_LARGE, 1))

    def test_gatekeeper_never_falls_back(self):
        with self.assertRaises(NoModelAvailable):
            run(self.g.gateway.complete(req(), ctx("gatekeeper")))
        self.assertEqual(self.g.gateway.routes.get("gatekeeper", None).on_exhausted, "pause")
        self.assertEqual(self.g.providers.sent, [])

    def test_no_unevaluated_model_is_ever_selected(self):
        g = carrow.build()
        g.evals.record("ask", carrow.B_LARGE, "", passed=False)      # the record is withdrawn
        g.health.force_open(g.catalogue[carrow.A_LARGE])
        with self.assertRaises(NoModelAvailable):
            run(g.gateway.complete(req(), ctx("ask")))
        self.assertEqual(g.providers.calls("b-large-2026-04-30"), [])

    def test_a_route_table_with_an_unevaluated_fallback_does_not_load(self):
        g = carrow.build()
        table = RouteTable(g.catalogue, EvalRecords())
        with self.assertRaises(RouteRejected):
            table.load("ask", {None: Route("default", (carrow.A_LARGE, carrow.B_LARGE), "error",
                                          frozenset(), 10)})

    def test_breakers_are_per_model_not_per_provider(self):
        resp = run(self.g.gateway.complete(req(), ctx("ask", hint="rewrite")))
        self.assertEqual(resp.model_id, carrow.A_SMALL)              # A's small model is fine

    def test_half_open_probe_closes_the_breaker(self):
        now = [0.0]
        g = carrow.build(clock=lambda: now[0], health_kw={"cooldown_s": 60})
        g.health.force_open(g.catalogue[carrow.A_LARGE])
        self.assertEqual(run(g.gateway.complete(req(), ctx("pager"))).model_id, carrow.B_LARGE)
        now[0] = 61.0
        self.assertEqual(run(g.gateway.complete(req(), ctx("pager"))).model_id, carrow.A_LARGE)
        self.assertFalse(g.health.circuit_open("provider_a", "a-large-2026-06-01"))


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class Fairness(unittest.TestCase):
    """Floors met, weights above floors, unused capacity redistributed (97.4.2)."""

    def simulate(self, demand: dict[str, int], seconds: int = 60, per_min: int = 60_000):
        now = [0.0]
        coord = LeaseCoordinator(clock=lambda: now[0], ttl_s=2.0, overcommit=1.0)
        coord.set_capacity("m", per_min)
        lim = Limiter("r1", coord, FairShare(carrow.SHARES), clock=lambda: now[0],
                      min_lease=100)
        got = {t: 0 for t in demand}
        for tick in range(seconds * 10):                     # 100 ms ticks
            now[0] = tick / 10
            for t, per_s in demand.items():                  # each tenant keeps 2 s queued
                queued = sum(w.tokens for w in lim.queues.get("m", []) if w.tenant == t)
                while queued < per_s * 2:
                    lim.enqueue("m", t, 100)
                    queued += 100
            for w in lim.dispatch("m"):
                got[w.tenant] += w.tokens
        return got

    def test_floors_are_met_and_weights_share_the_rest(self):
        heavy = {t: 10_000 for t in carrow.SHARES}           # everyone wants far more than exists
        got = self.simulate(heavy)
        total = sum(got.values())
        self.assertGreater(total, 0.9 * 60_000)              # the account limit is used
        for t, s in carrow.SHARES.items():
            self.assertGreaterEqual(got[t] / total, s.floor - 0.01, t)
        # Above the floors, by weight: Pager (4) gets more than Ask (3), and so on.
        order = sorted(got, key=got.get, reverse=True)
        self.assertEqual(order, ["sre", "devprod-ask", "devprod-maint", "security"])

    def test_only_pager_and_maintainer_waiting(self):
        got = self.simulate({"sre": 10_000, "devprod-maint": 10_000})
        above = {t: got[t] - carrow.SHARES[t].floor * sum(got.values()) for t in got}
        self.assertAlmostEqual(above["sre"] / above["devprod-maint"], 2.0, delta=0.25)

    def test_a_lone_tenant_gets_the_whole_limit(self):
        got = self.simulate({"devprod-maint": 10_000})
        self.assertGreater(got["devprod-maint"], 0.9 * 60_000)

    def test_waiting_has_a_deadline(self):
        g = carrow.build(tokens_per_min=60)                  # one token a second
        with self.assertRaises(CapacityTimeout) as e:
            run(g.gateway._call_with_retries(req(), g.catalogue[carrow.A_LARGE], ctx(),
                                             _monotonic() + 0.1))
        self.assertEqual(e.exception.error_class, "rate_limited")


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class Leases(unittest.TestCase):

    def test_a_dead_replica_loses_at_most_one_lease(self):
        now = [0.0]
        coord = LeaseCoordinator(clock=lambda: now[0], ttl_s=2.0, overcommit=1.0)
        coord.set_capacity("m", 60_000)                       # 2,000 tokens per lease period
        grant, _ = coord.lease("m", "dying", 2_000)
        self.assertEqual(grant, 2_000)
        self.assertEqual(coord.lease("m", "alive", 500)[0], 0)  # all leased out, for now
        now[0] = 2.01                                           # the dead replica's lease expires
        self.assertEqual(coord.lease("m", "alive", 500)[0], 500)

    def test_coordinator_down_then_static_share(self):
        now = [0.0]
        coord = LeaseCoordinator(clock=lambda: now[0], ttl_s=2.0)
        coord.set_capacity("m", 60_000)
        lim = Limiter("r1", coord, FairShare({}), clock=lambda: now[0], min_lease=1000)
        lim.enqueue("m", "t", 500)
        self.assertEqual(len(lim.dispatch("m")), 1)            # on a normal lease
        coord.available = False
        lim.enqueue("m", "t", 500)
        self.assertEqual(len(lim.dispatch("m")), 1)            # on what is left of it
        lim.enqueue("m", "t", 400)                             # more than is left: ask, and fail
        self.assertEqual(lim.dispatch("m"), [])
        self.assertTrue(lim.degraded)
        lim.queues["m"].clear()
        now[0] = 3.0                                            # lease gone; static share
        for _ in range(3):
            lim.enqueue("m", "t", 100)
        granted = lim.dispatch("m")
        static = 60_000 * 2 / 60 / 3 * 0.5                      # about 333 per period
        self.assertEqual(sum(w.tokens for w in granted), 300)
        self.assertLessEqual(sum(w.tokens for w in granted), static)


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class Caching(unittest.TestCase):

    def test_prefix_is_byte_stable_whatever_the_tool_order(self):
        g = carrow.build()
        e = g.catalogue[carrow.A_LARGE]
        a = ProviderAAdapter(None)
        r1 = req(tools=TOOLS, prefix_end=1)
        r2 = req(tools=list(reversed(TOOLS)), prefix_end=1)
        frozen = {json.dumps(t, sort_keys=True) for t in TOOLS}       # supplied as a set
        r3 = req(tools=[json.loads(t) for t in frozen], prefix_end=1)
        self.assertEqual(a.prefix_bytes(e, r1), a.prefix_bytes(e, r2))
        self.assertEqual(a.prefix_bytes(e, r1), a.prefix_bytes(e, r3))
        self.assertEqual(a.encode(e, r1), a.encode(e, r2))
        b = ProviderBAdapter(None)
        self.assertEqual(b.prefix_bytes(g.catalogue[carrow.B_LARGE], r1),
                         b.prefix_bytes(g.catalogue[carrow.B_LARGE], r2))

    def test_a_changed_prefix_is_found_by_segment(self):
        a, e = ProviderAAdapter(None), carrow.build().catalogue[carrow.A_LARGE]
        before = segment_hashes(a, e, req(tools=TOOLS, prefix_end=1))
        after = segment_hashes(a, e, req(tools=TOOLS + [{"name": "chat.post", "parameters": {}}],
                                         prefix_end=1))
        self.assertEqual([k for k in before if before[k] != after[k]], ["tools"])
        self.assertIsNotNone(divergence(a.prefix_bytes(e, req(tools=TOOLS)),
                                        a.prefix_bytes(e, req(tools=TOOLS[:2]))))

    def test_response_cache_only_for_temperature_zero_requests_marked_cacheable(self):
        g = carrow.build()
        for r, expect_cached in ((req(cacheable=True, temperature=0), True),
                                 (req(cacheable=True), False),
                                 (req(temperature=0), False)):
            g.providers.sent.clear()
            run(g.gateway.complete(r, ctx("ask", hint="rewrite")))
            second = run(g.gateway.complete(r, ctx("ask", hint="rewrite")))
            self.assertEqual(second.from_cache, expect_cached)
            self.assertEqual(len(g.providers.sent), 1 if expect_cached else 2)

    def test_permission_scoped_requests_are_keyed_by_principal(self):
        g = carrow.build()
        r = req(cacheable=True, temperature=0, permission_scoped=True)
        run(g.gateway.complete(r, ctx("ask", hint="rewrite", principal="alice")))
        bob = run(g.gateway.complete(r, ctx("ask", hint="rewrite", principal="bob")))
        self.assertFalse(bob.from_cache)

    def test_the_cache_alert_of_section_97_5_1(self):
        m = PrefixMonitor()
        week = 7 * 86400
        t = 0.0
        while t < week:                                     # a week at 71% cached
            m.record("ask", "provider_a/large", 100_000, 71_000, t)
            t += 300
        self.assertEqual(m.alerts, [])
        m.record("ask", "provider_a/large", 100_000, 34_000, t)        # the release
        alert = m.record("ask", "provider_a/large", 100_000, 34_000, t + 300)
        self.assertIsNotNone(alert)
        self.assertAlmostEqual(alert.baseline, 0.71, places=2)
        self.assertAlmostEqual(alert.share, 0.34, places=2)

    def test_usage_records_feed_the_monitor(self):
        g = carrow.build()
        g.providers.answer("a-large-2026-06-01", Answer(input_tokens=60_000, cached=40_000))
        run(g.gateway.complete(req(), ctx("ask")))
        q = g.monitor._w[("ask", carrow.A_LARGE)]
        self.assertEqual((q[-1][1], q[-1][2]), (60_000, 40_000))


@unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
class Accounting(unittest.TestCase):

    def test_cost_at_write_time_under_the_version_in_force(self):
        g = carrow.build()
        g.providers.answer("a-large-2026-06-01", Answer(input_tokens=12_000, cached=8_400,
                                                         output_tokens=400))
        run(g.gateway.complete(req(), ctx("pager", ticket="t-9")))
        rec, = g.usage.records()
        # 3,600 uncached at $3, 8,400 cached at $0.30, 400 out at $15, per million
        self.assertEqual(rec.cost_usd, Decimal("0.019320"))
        self.assertEqual(rec.price_version, "a-2026.01")
        self.assertEqual(g.budgets.settled["t-9"], Decimal("0.019320"))
        # The provider changes prices; the old record does not move.
        later = datetime.now(timezone.utc) + timedelta(seconds=1)
        g.catalogue.add_price(g.catalogue[carrow.A_LARGE].price,
                              price("a-2026.02", "2", "0.20", "10", effective=later))
        self.assertEqual(g.usage.records()[0].cost_usd, Decimal("0.019320"))

    def test_reasoning_tokens_are_billed(self):
        g = carrow.build()
        g.providers.answer("b-large-2026-04-30", Answer(input_tokens=1000, output_tokens=100,
                                                         reasoning=900))
        g.health.force_open(g.catalogue[carrow.A_LARGE])
        run(g.gateway.complete(req(), ctx("ask")))
        rec, = g.usage.records()
        self.assertEqual((rec.output_tokens, rec.reasoning_tokens), (100, 900))
        self.assertEqual(rec.cost_usd, Decimal("0.018000"))      # $3 + 1,000 x $15, per million

    def test_reconciliation_opens_a_ticket_above_one_percent(self):
        g = carrow.build()
        for i in range(10):
            run(g.gateway.complete(req(), ctx("ask", run=f"r{i}")))
        day = g.usage.records()[0].at.date()
        ours = sum(r.cost_usd for r in g.usage.records())
        self.assertIsNone(g.usage.reconcile("provider_a", day, ours * Decimal("1.005")))
        self.assertIsNotNone(g.usage.reconcile("provider_a", day, ours * Decimal("1.03")))
        self.assertEqual(len(g.usage.tickets), 1)

    def test_a_lost_usage_write_does_not_fail_the_call(self):
        g = carrow.build()
        g.usage.available = False
        resp = run(g.gateway.complete(req(), ctx("ask")))
        self.assertEqual(resp.stop_reason, "stop")
        self.assertEqual(len(g.usage.pending), 1)
        g.usage.available = True
        self.assertEqual(g.usage.flush(), 1)
        self.assertEqual(len(g.usage.records()), 1)

    def test_price_estimate_for_reservation(self):
        g = carrow.build()
        est = g.gateway.price(req(max_output=400), "pager", "summary")
        self.assertEqual(est.output_tokens, 400)
        self.assertGreater(est.usd, Decimal("0.006"))             # at least 400 x $15 per million

    def test_streaming_ends_with_the_settled_response(self):
        g = carrow.build()
        g.providers.answer("a-large-2026-06-01", Answer(text="three short words"))

        async def collect():
            return [d async for d in g.gateway.stream(req(), ctx("ask"))]
        deltas = run(collect())
        self.assertEqual("".join(d.text for d in deltas), "three short words")
        self.assertTrue(deltas[-1].done)
        self.assertIsNotNone(deltas[-1].response.ttft_ms)


def _monotonic():
    import time
    return time.monotonic()


async def _timed(aw):
    import time
    t0 = time.monotonic()
    await aw
    return time.monotonic() - t0


async def _expect(aw, exc):
    try:
        await aw
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__}")


if __name__ == "__main__":
    unittest.main()
