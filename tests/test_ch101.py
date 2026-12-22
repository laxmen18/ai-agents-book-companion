"""Chapter 101: the security and policy plane, held to section 101.9.1's five
kinds of test (bundles, broker, approvals, egress, tenancy), and to the
identity, audit and shadow-mode claims of 101.1, 101.3 and 101.7."""
import asyncio
import re
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from tests._path import BOOK, COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from agentplatform.security import approvals as ap
    from agentplatform.security.audit import (AuditLog, AuditUnavailable, acted_after_revocation,
                                              fast_approvals)
    from agentplatform.security.broker import (Broker, CapabilityService, GrantStore, InvalidGrant,
                                               NotAuthorized, SandboxAttestation, TokenIssuer)
    from agentplatform.security.egress import SecureEgressProxy
    from agentplatform.security.identity import AuthError, Edge, RunTokens, Signer
    from agentplatform.security.policy import (Engine, InvalidBundle, PolicyLibrary, PolicyState,
                                               compile_bundle, parse_rules, release_needs, shadow,
                                               unmatched_tools)
    from agentplatform.tools import carrow as tools_carrow
    from agentplatform.tools.permissions import Capability
    from agentplatform.tools.sandbox import EgressPolicy, SandboxViolation
    from agentplatform.tools.spec import CredentialNeed
    from agentplatform.types import ToolCall

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
KEY = b"platform-security-signing-key"


def run(c):
    return asyncio.run(c)


def printed_pager_yaml() -> str:
    text = next((BOOK / "manuscript").glob("ch101_*.md")).read_text()
    return re.search(r"```yaml\n(.*?)```", text, re.S).group(1)


BASE, _ = None, None


def base_rules():
    return parse_rules("rules:\n  - id: base-default-deny\n    when: {}\n    then: deny\n")[1]


def pager_ctx(service="checkout-api", severity="sev1"):
    return (SimpleNamespace(product="pager", run_id="r1", tenant="sre"),
            PolicyState("r1", "pager", {"alert": {"service": service, "severity": severity}}))


def step_call(i=1, risk="restart_single_replica"):
    return ToolCall(f"c{i}", "runbooks.execute_step",
                    {"runbook": "rb-12", "step": {"n": i, "risk": risk}, "service": "checkout-api"})


def fixed(yaml: str) -> str:
    """Move the cumulative rule above the per-step rule: the fix of 101.3."""
    lines = yaml.split("\n")
    start = next(i for i, l in enumerate(lines) if "id: pager-runbook-cumulative" in l)
    end = next(i for i, l in enumerate(lines) if "id: pager-runbook-other" in l)
    block = lines[start:end]
    rest = lines[:start] + lines[end:]
    at = next(i for i, l in enumerate(rest) if "id: pager-runbook-safe-steps" in l)
    return "\n".join(rest[:at] + block + rest[at:])


@SKIP
class Bundles(unittest.TestCase):
    def engine(self, yaml):
        return Engine(compile_bundle("pager", "2026.09.14-3", yaml, base_rules(), KEY))

    def test_the_printed_bundle_has_the_ordering_bug_and_the_suite_finds_it(self):
        ctx, state = pager_ctx()
        state.counts["runbooks.execute_step"] = 3                 # three actions already
        printed = self.engine(printed_pager_yaml()).decide(step_call(4), ctx, state)
        self.assertEqual(printed.rule_id, "pager-runbook-safe-steps")   # the bug
        good = self.engine(fixed(printed_pager_yaml())).decide(step_call(4), ctx, state)
        self.assertEqual((good.kind, good.approver), ("ask", "oncall_secondary:checkout-api"))

    def test_boundaries_just_inside_and_just_outside(self):
        e = self.engine(fixed(printed_pager_yaml()))
        ctx, state = pager_ctx()
        d = e.decide(step_call(1), ctx, state)
        self.assertEqual((d.kind, d.approver, d.expires_in_s), ("ask", "oncall:checkout-api", 600))
        self.assertEqual(e.decide(step_call(1, risk="drain_node"), ctx, state).kind, "deny")
        ctx3, state3 = pager_ctx(severity="sev3")
        self.assertEqual(e.decide(step_call(1), ctx3, state3).kind, "deny")
        state.counts["runbooks.execute_step"] = 2                    # two: not yet cumulative
        self.assertEqual(e.decide(step_call(3), ctx, state).approver, "oncall:checkout-api")
        post = ToolCall("p", "chat.post_incident_summary", {"channel": "inc-4411", "text": "x"})
        self.assertTrue(e.decide(post, ctx, state).record)
        stray = ToolCall("p", "chat.post_incident_summary", {"channel": "general", "text": "x"})
        self.assertEqual(e.decide(stray, ctx, state).kind, "deny")

    def test_every_tool_in_scope_is_named_by_a_rule_or_deliberately_not(self):
        b = compile_bundle("pager", "v", fixed(printed_pager_yaml()), base_rules(), KEY)
        scope = [r.partition("@")[0] for r in tools_carrow.SCOPES["pager"]]
        self.assertEqual(unmatched_tools(b, scope), [])

    def test_signatures_age_and_no_bundle(self):
        now = [0.0]
        lib = PolicyLibrary(KEY, clock=lambda: now[0])
        b = compile_bundle("pager", "v1", printed_pager_yaml(), base_rules(), KEY)
        forged = compile_bundle("pager", "v1", printed_pager_yaml(), base_rules(), b"not-the-key")
        with self.assertRaises(InvalidBundle):
            lib.load(forged)
        ctx, state = pager_ctx()
        self.assertEqual(lib.decide(step_call(), ctx, state).kind, "deny")   # none: denied
        lib.load(b)
        self.assertEqual(lib.decide(step_call(), ctx, state).kind, "ask")
        now[0] = 25 * 3600                                         # kept past 24 h: deny
        self.assertEqual(lib.decide(step_call(), ctx, state).kind, "deny")

    def test_shadow_diff_and_the_second_reviewer_for_a_loosening(self):
        live = self.engine(fixed(printed_pager_yaml()))
        loose_yaml = fixed(printed_pager_yaml()).replace(
            "then: {approve: {by: \"oncall:{context.alert.service}\", expires_in: 10m}}",
            "then: allow")
        cand = self.engine(loose_yaml)
        recorded = []
        for i in range(10):
            ctx, state = pager_ctx()
            recorded.append((step_call(i), ctx, state))
        diff = shadow(live, cand, recorded)
        self.assertEqual(diff.moved, {("ask", "allow"): 10})
        self.assertTrue(diff.loosening)
        self.assertEqual(release_needs(diff), ["security-reviewer", "second-security-reviewer"])


def broker_with(cap_perms=("telemetry:use",)):
    caps = CapabilityService()
    caps.current_caps["r1"] = Capability("svc:pager", frozenset(cap_perms), None, 0, time.time() + 600)
    return Broker(caps, GrantStore(), TokenIssuer()), caps


def tool(needs=(CredentialNeed("telemetry", ("read",), "telemetry:use"),)):
    return tools_carrow.spec("telemetry.query_metrics", "Query a metric for a service.") \
        .replace(credentials=tuple(needs))


@SKIP
class BrokerTests(unittest.TestCase):
    def test_once_only_right_image_right_run_before_expiry(self):
        b, _ = broker_with()
        t = tool()
        g = run(b.grant("svc:pager", t, "r1", ttl_s=60))
        self.assertNotIn("tok_", g.handle)
        with self.assertRaises(InvalidGrant):
            run(b.redeem(g.handle, SandboxAttestation("sha256:other", "r1")))   # wrong sandbox
        g2 = run(b.grant("svc:pager", t, "r1", ttl_s=60))
        creds = run(b.redeem(g2.handle, SandboxAttestation(t.image, "r1")))
        self.assertEqual((creds.tokens[0].subject, creds.tokens[0].actor), ("svc:pager", "run:r1"))
        with self.assertRaises(InvalidGrant):
            run(b.redeem(g2.handle, SandboxAttestation(t.image, "r1")))          # second use
        g3 = run(b.grant("svc:pager", t, "r1", ttl_s=0))
        time.sleep(0.01)
        with self.assertRaises(InvalidGrant):
            run(b.redeem(g3.handle, SandboxAttestation(t.image, "r1")))          # expired

    def test_a_permission_revoked_before_grant_is_refused(self):
        b, caps = broker_with()
        caps.current_caps["r1"] = Capability("svc:pager", frozenset(), None, 0, time.time() + 600)
        with self.assertRaises(NotAuthorized):
            run(b.grant("svc:pager", tool(), "r1", ttl_s=60))

    def test_tokens_revoked_at_run_end(self):
        b, _ = broker_with()
        t = tool()
        run(b.redeem(run(b.grant("svc:pager", t, "r1", ttl_s=60)).handle,
                     SandboxAttestation(t.image, "r1")))
        self.assertEqual(b.end_of_run("r1"), 1)


@SKIP
class Identity(unittest.TestCase):
    def test_the_principal_never_comes_from_the_body(self):
        edge = Edge()
        with self.assertRaises(AuthError):
            edge.principal_from(workload=edge.service_token("gatekeeper-backend"),
                                body={"principal": "user:ceo"})
        self.assertEqual(edge.principal_from(session=edge.login("dana")), "user:dana")
        backend = edge.service_token("ask-backend")
        self.assertEqual(edge.principal_from(workload=backend,
                                             on_behalf_session=edge.login("eli")), "user:eli")

    def test_the_change_systems_signed_webhook(self):
        edge = Edge()
        edge.webhooks["change-system"] = Signer()
        hook = edge.webhooks["change-system"].sign({"requester": "user:fay"})
        self.assertEqual(edge.principal_from(workload=edge.service_token("change-system"),
                                             webhook=("change-system", hook, {})), "user:fay")
        forged = Signer().sign({"requester": "user:root"})
        with self.assertRaises(AuthError):
            edge.principal_from(workload=edge.service_token("change-system"),
                                webhook=("change-system", forged, {}))

    def test_a_worker_cannot_change_the_principal(self):
        tokens = RunTokens()
        tok = tokens.issue("r1", "user:dana", "ask", "devprod-ask")
        good = SimpleNamespace(run_id="r1", principal="user:dana", product="ask", tenant="devprod-ask")
        tokens.check(tok, good)
        bad = SimpleNamespace(**{**good.__dict__, "principal": "user:admin"})
        with self.assertRaises(AuthError):
            tokens.check(tok, bad)


@SKIP
class Approvals(unittest.TestCase):
    def setUp(self):
        self.now = [datetime(2026, 9, 14, 3, 15, tzinfo=timezone.utc)]
        self.audit = AuditLog()
        self.pages = []
        self.svc = ap.ApprovalService(
            ap.Schedule({"oncall:checkout-api": "user:dana",
                         "oncall_secondary:checkout-api": "user:eli", "ic:checkout-api": None}),
            self.audit, clock=lambda: self.now[0], page=self.pages.append)
        engine = Engine(compile_bundle("pager", "v", fixed(printed_pager_yaml()), base_rules(), KEY))
        ctx, state = pager_ctx()
        self.calls = [step_call(1)]
        self.decision = engine.decide(self.calls[0], ctx, state)

    def make(self, **kw):
        req = ap.approval_request("r1", "pager", "svc:pager", self.calls, self.decision,
                                  summary="restart one replica", now=self.now[0],
                                  escalation=("oncall_secondary:checkout-api", "ic:checkout-api"),
                                  **kw)
        return run(self.svc.request(req)), req

    def test_binding(self):
        aid, req = self.make()
        st = self.svc.decide(aid, "user:dana", True, seen_hash=req.calls_hash)
        self.assertTrue(st.binds(self.calls))
        self.assertFalse(st.binds([step_call(1, risk="read_only")]))    # re-planned: new request

    def test_expiry_escalation_and_silence_is_denial(self):
        aid, _ = self.make()
        self.now[0] += timedelta(minutes=11)
        self.svc.tick()
        self.assertEqual(run(self.svc.status(aid)).route, "oncall_secondary:checkout-api")
        self.now[0] += timedelta(minutes=11)
        self.svc.tick()                                       # ic has nobody: exhausted
        self.assertEqual(run(self.svc.status(aid)).state, "expired")
        self.assertEqual(len(self.pages), 1)
        self.assertEqual(self.audit.rows("pager")[-1]["decision"], "expired")

    def test_a_schedule_gap_falls_through_at_once(self):
        self.svc.schedule.oncall["oncall:checkout-api"] = None
        aid, _ = self.make()
        self.assertEqual(run(self.svc.status(aid)).route, "oncall_secondary:checkout-api")

    def test_canaries_are_never_executable_and_audited_before_the_run_hears(self):
        heard = []
        self.svc.listeners.append(lambda run_id, aid, d: heard.append(
            (d, len(self.audit.rows("pager")))))
        aid, _ = self.make(canary=True)
        st = self.svc.decide(aid, "user:dana", True)
        self.assertEqual(st.state, "denied")
        self.assertEqual(heard, [("approved_canary", 2)])     # request and decision both written

    def test_fast_approvals_query(self):
        for i in range(25):
            self.calls = [step_call(i)]
            aid, _ = self.make()
            self.svc.decide(aid, "user:dana", True)
        rows = fast_approvals(self.audit)
        self.assertEqual(rows[0][0], "user:dana")
        self.assertEqual(rows[0][3], 1.0)                     # all decided in under five seconds


@SKIP
class Audit(unittest.TestCase):
    def test_hash_chain_tamper_and_anchor(self):
        log = AuditLog()
        for i in range(5):
            log.append("policy.decision", product="pager", run_id=f"r{i}", decision="allow")
        self.assertIsNone(log.verify("pager"))
        log.anchor()
        log.zones[0].db.execute("UPDATE audit SET body='{\"decision\": \"deny\"}' WHERE seq=2")
        self.assertEqual(log.verify("pager"), 2)

    def test_durable_before_return_or_not_at_all(self):
        log = AuditLog()
        log.zones[1].up = False
        with self.assertRaises(AuditUnavailable):
            log.append("policy.decision", product="pager", run_id="r1")
        self.assertEqual(log.rows("pager", zone=0), [])

    def test_query_two_returns_nothing_when_the_control_held(self):
        log = AuditLog()
        log.append("policy.decision", product="ask", run_id="r1", principal="user:al",
                   decision="allow", required_permissions=["corpus:postmortems:read"])
        revoked_at = time.time()
        self.assertEqual(acted_after_revocation(log, [("user:al", "corpus:postmortems:read",
                                                       revoked_at)]), [])
        time.sleep(0.01)
        log.append("policy.decision", product="ask", run_id="r2", principal="user:al",
                   decision="allow", required_permissions=["corpus:postmortems:read"])
        self.assertEqual(len(acted_after_revocation(log, [("user:al", "corpus:postmortems:read",
                                                           revoked_at)])), 1)


@SKIP
class Egress(unittest.TestCase):
    def setUp(self):
        dns = {"api.vendor.example": "93.184.215.10", "metadata.example": "169.254.169.254",
               "inner.example": "10.0.0.7", "rebind.example": "93.184.215.20",
               "status.internal": "10.1.2.3"}
        self.dns = dns
        self.proxy = SecureEgressProxy(resolver=lambda h: dns[h],
                                       declared_internal={"ops.status": {"status.internal"}},
                                       max_body={"ops.search": 1000},
                                       vendor_keys={"api.vendor.example": "vk_live_x"})
        self.pol = lambda tool, hosts, ro=True: EgressPolicy(tool, "r1", frozenset(hosts), ro)

    def refused(self, policy, host, **kw):
        with self.assertRaises(SandboxViolation):
            run(self.proxy.request(policy, kw.pop("method", "GET"), host, **kw))

    def test_private_ranges_and_metadata(self):
        self.refused(self.pol("ops.fetch", {"metadata.example"}), "metadata.example")
        self.refused(self.pol("ops.fetch", {"inner.example"}), "inner.example")
        run(self.proxy.request(self.pol("ops.status", {"status.internal"}), "GET", "status.internal"))

    def test_rebinding_is_defeated_by_pinning(self):
        p = self.pol("ops.fetch", {"rebind.example"})
        run(self.proxy.request(p, "GET", "rebind.example"))
        self.dns["rebind.example"] = "127.0.0.1"                   # the name moves after the check
        run(self.proxy.request(p, "GET", "rebind.example"))
        self.assertEqual(self.proxy.sent[-1][1], "93.184.215.20")   # still the pinned address

    def test_redirects_are_rechecked(self):
        self.proxy.responses[("api.vendor.example", "/")] = {"status": 302,
                                                             "location": "inner.example"}
        self.refused(self.pol("ops.fetch", {"api.vendor.example", "inner.example"}),
                     "api.vendor.example")

    def test_oversized_bodies_and_vendor_keys(self):
        self.refused(self.pol("ops.search", {"api.vendor.example"}, ro=False), "api.vendor.example",
                     method="POST", body="x" * 2_000_000)
        self.assertEqual(len(self.proxy.alerts), 1)
        run(self.proxy.request(self.pol("ops.x", {"api.vendor.example"}), "GET", "api.vendor.example"))
        self.assertIn("authorization", self.proxy.sent[-1][2])
        self.assertNotIn("vk_live_x", repr(self.proxy.sent))


@SKIP
class Tenancy(unittest.TestCase):
    def test_a_cache_seeded_by_one_tenant_is_cold_for_another(self):
        from agentplatform.gateway import carrow as gw
        from tests.test_ch97 import ctx, req
        g = gw.build()
        r = req(cacheable=True, temperature=0)
        run(g.gateway.complete(r, ctx("ask", hint="rewrite")))
        other = ctx("pager", hint="evidence_gathering")
        other = other.__class__(**{**other.__dict__})
        hit = run(g.gateway.cache.get(r, g.catalogue[gw.A_SMALL], other))
        self.assertIsNone(hit)


if __name__ == "__main__":
    unittest.main()
