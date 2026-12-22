"""Chapter 103: the control surface. Admission in the run service, progress
that leaks nothing, the kill switch's rules and its drill, the approval
inbox, and the TypeScript edge run under Node."""
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path

from tests._path import COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from agentplatform.api import console, progress, service
    from agentplatform.kernel import carrow as kc
    from agentplatform.kernel.budget import platform_stack
    from agentplatform.kernel.runs import Event, RunSpec
    from agentplatform.security.identity import AuthError
    from tests.test_ch98 import pager_script, pager_spec, platform, c
    from agentplatform.gateway.fake import Answer

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")


def run(coro):
    return asyncio.run(coro)


def deps(P=None):
    P = P or platform()
    cfgs = kc.configs()
    ident = service.Identity()
    products = {n: service.Product(n, t) for n, t in
                {"pager": "sre", "ask": "devprod-ask"}.items()}
    releases = {("pager", "2.4.0"): cfgs["pager"], ("pager", "2.5.0"): cfgs["pager"],
                ("ask", "3.1.0"): cfgs["ask"]}
    stacks = {"sre": platform_stack(tenant_day=2000), "devprod-ask": platform_stack(tenant_day=0.1)}
    d = service.Deps(ident, service.Configs(products, releases), P.deps.killswitch,
                     service.Rollouts({"pager": "2.4.0", "ask": "3.1.0"}), service.Estimator(),
                     service.AdmissionBudgets(stacks, {"pager": 900, "ask": 400}),
                     service.Triggers(), P.store, service.Changes())
    return d, P


@SKIP
class Admission(unittest.TestCase):
    def test_a_run_is_created_and_queued_with_a_token(self):
        d, P = deps()
        req = service.CreateRequest("pager", {"goal": "checkout 5xx"},
                                    d.identity.sign_principal("svc:pager"))
        a = run(service.create(req, d))
        self.assertTrue(a.ok)
        rid = a.run["id"]
        token = P.store._x("SELECT token FROM run_meta WHERE run_id=?", (rid,)).fetchone()[0]
        claims = d.identity.tokens.verify(token)
        self.assertEqual((claims.principal, claims.product, claims.tenant),
                         ("svc:pager", "pager", "sre"))
        self.assertEqual(P.store.queued(), 1)

    def test_refusals_are_specific(self):
        d, P = deps()
        P.store.halt("pager", "drill")
        a = run(service.create(service.CreateRequest("pager", {"goal": "x"},
                                                     d.identity.sign_principal("svc:pager")), d))
        self.assertEqual(a.problem, {"type": "product-halted", "status": 503})
        b = run(service.create(service.CreateRequest("ask", {"goal": "x"},
                                                     d.identity.sign_principal("user:al")), d))
        self.assertEqual((b.problem["type"], b.problem["status"]), ("budget/tenant-daily", 429))
        self.assertIn("retry_after", b.problem)

    def test_a_forged_principal_is_refused(self):
        d, _ = deps()
        forged = service.Identity().sign_principal("user:ceo")     # not the edge's key
        with self.assertRaises(AuthError):
            run(service.create(service.CreateRequest("pager", {}, forged), d))

    def test_known_untrusted_sources_cannot_be_declared_trusted(self):
        t = service.Triggers().classify({"kind": "inbound_email", "untrusted": False})
        self.assertTrue(t.untrusted)

    def test_a_principal_keeps_its_release_during_a_canary(self):
        r = service.Rollouts({"pager": "2.4.0"})
        r.canary["pager"] = ("2.5.0", 0.10)
        p = service.Principal
        got = [r.release_for("pager", p(f"user:{i}")) for i in range(1000)]
        self.assertAlmostEqual(got.count("2.5.0") / 1000, 0.10, delta=0.03)
        self.assertEqual({r.release_for("pager", p("user:7")) for _ in range(5)},
                         {r.release_for("pager", p("user:7"))})


@SKIP
class Progress(unittest.TestCase):
    def test_nothing_internal_leaves_and_resume_is_exact(self):
        P = platform()
        kc.model_script(P.g,
            Answer(text="", tool_calls=[c("1", "telemetry.query_metrics", service="CANARY-svc-91",
                                          metric="errors", window="15m")]),
            Answer(text="Done."))
        P.g.providers.answer("a-large-2026-06-01", Answer(text="Done."))
        run(P.submit(pager_spec()))
        run(P.drain())
        events = run(progress.stream(P.store, "run-1", "pager"))
        text = json.dumps(events)
        self.assertIn("Checking errors for CANARY-svc-91", text)        # the label, by design
        for internal in ("policy_rule", "bundle", "telemetry.query_metrics", "\"key\""):
            self.assertNotIn(internal, text)
        later = run(progress.stream(P.store, "run-1", "pager", last_event_id=events[0]["id"]))
        self.assertEqual(later, events[1:])
        self.assertTrue(progress.sse(events).startswith(f"id: {events[0]['id']}\n"))

    def test_labels_fall_back_with_a_lint_warning(self):
        lint = []
        self.assertEqual(progress.label("pager", "ops.tool_03", {}, lint), progress.GENERIC)
        self.assertEqual(len(lint), 1)

    def test_webhooks_at_least_once_signed_and_deduplicated(self):
        now = [0.0]
        attempts = []

        def send(url, body, headers):
            attempts.append(headers["x-signature"])
            return 500 if len(attempts) < 3 else 200
        w = progress.Webhooks(b"k", send, clock=lambda: now[0])
        w.enqueue("https://hooks.example/a", {"id": 7, "type": "terminal"})
        for t in range(0, 200, 5):
            now[0] = t
            w.tick()
        self.assertEqual(len(w.delivered), 1)
        seen, ordered = set(), []
        for body in [w.delivered[0][1]] * 2:                    # delivered twice: dropped once
            progress.receive(seen, ordered, body)
        self.assertEqual(len(ordered), 1)


def op(name, *roles):
    return console.Operator(name, frozenset(roles))


@SKIP
class KillSwitch(unittest.TestCase):
    def test_who_may_pull_and_release(self):
        P = platform()
        ctl = console.Controls(P.store, P.audit, P.tools.plane)
        with self.assertRaises(console.Refused):
            run(ctl.halt_product("pager", op("al", "product_team"), typed="pager", reason="x"))
        with self.assertRaises(console.Refused):
            run(ctl.halt_product("pager", op("dana", "product_owner"), typed="pagr", reason="x"))
        with self.assertRaises(console.Refused):
            run(ctl.halt_platform(op("lee", "platform_oncall_lead"),
                                  op("lee", "platform_oncall_lead"), "x"))
        run(ctl.halt_product("pager", op("dana", "product_owner"), typed="pager", reason="drill"))
        with self.assertRaises(console.Refused):
            ctl.release("pager", op("dana", "product_owner"), note=" ")
        ctl.release("pager", op("dana", "product_owner"), note="drill over")
        kinds = [r["kind"] for r in P.audit.rows()]
        self.assertIn("killswitch.product", kinds)
        self.assertIn("killswitch.release", kinds)

    def test_the_monthly_drill_stops_every_run_within_one_step(self):
        P = platform()
        P.g.providers.answer("a-large-2026-06-01", Answer(text="", tool_calls=[
            c("1", "telemetry.query_metrics", service="s", metric="errors", window="15m")]))

        async def go():
            for i in range(6):
                await P.submit(pager_spec(f"run-{i}"))
            await P.drain(workers=3, timeout=0.3, until=lambda: False)
            t0 = time.monotonic()
            ctl = console.Controls(P.store, P.audit, P.tools.plane)
            await ctl.halt_product("pager", op("oncall", "platform_oncall"), typed="pager",
                                   reason="monthly drill")
            P.store.resume_scope("pager")      # the drill measures the cancel, then lets claims run
            await P.drain(workers=3, timeout=5)
            return time.monotonic() - t0
        took = run(go())
        states = {m for _, m, _ in P.store.runs()}
        self.assertEqual(states, {"cancelled"})
        self.assertLess(took, 10)

    def test_a_tool_halt_lets_the_run_plan_around_it(self):
        P = platform()
        ctl = console.Controls(P.store, P.audit, P.tools.plane)
        ctl.halt_tool("deploys.list_recent@1", op("o", "platform_oncall"), "paginating")
        self.assertTrue(P.tools.plane.executor.breakers.is_open("deploys.list_recent"))

    def test_break_glass_is_recorded_and_content_follows_permissions(self):
        from agentplatform.security.audit import AuditLog
        audit, notes = AuditLog(), []
        with self.assertRaises(console.Refused):
            console.break_glass(audit, notes.append, op("o", "platform_oncall"), "r1", "")
        console.break_glass(audit, notes.append, op("o", "platform_oncall"), "r1", "SEV1 review")
        self.assertEqual(len(notes), 1)
        self.assertIn("[not shown", console.visible_content(frozenset(), frozenset({"x"}), "secret"))

    def test_attention_order_and_diff(self):
        runs = [{"id": 1, "machine": "awaiting_approval", "suspended_s": 30},
                {"id": 2, "machine": "cancelling", "effect_in_doubt": True},
                {"id": 3, "machine": "awaiting_approval", "suspended_s": 900}]
        self.assertEqual([r["id"] for r in console.attention_order(runs)], [2, 3, 1])
        self.assertEqual(console.first_divergence(["a", "b", "c"], ["a", "x", "c"]), 1)


@SKIP
class InboxTests(unittest.TestCase):
    def test_no_bulk_approval_and_the_weekly_report(self):
        P = platform()
        inbox = console.Inbox(P.approvals)
        with self.assertRaises(console.Refused):
            inbox.approve_many(["a"], "user:dana")
        from tests.test_ch101 import Approvals
        t = Approvals()
        t.setUp()
        for i in range(25):
            t.calls = [__import__("tests.test_ch101", fromlist=["step_call"]).step_call(i)]
            aid, _ = t.make()
            t.svc.decide(aid, "user:dana", True)
        self.assertEqual(console.Inbox(t.svc).policy_candidates(), ["pager-runbook-safe-steps"])


NODE_TEST = r"""
import * as edge from "./edge.js";
const created = [];
edge.install({
  async create(r) {
    if (r.agent === "halted") return { ok: false, problem: { type: "product-halted", status: 503 } };
    if (r.agent === "broke") return { ok: false, problem: { type: "budget/tenant-daily", status: 429, retry_after: 3600 } };
    const run = { id: "run_" + (created.length + 1), status: "queued" };
    created.push(r); return { ok: true, run };
  }
}, { async waitForTerminal(id, s) { return { id, status: "answered", result: "done" }; } });
const auth = { principalFrom(h) { return h.authorization ? { id: "user:al", signed() { return "sig"; } } : null; } };
const req = (body, key) => ({ method: "POST", path: "/v1/runs",
  headers: Object.assign({ authorization: "x" }, key ? { "idempotency-key": key } : {}), body });
const out = {};
out.first = await edge.handle(req({ agent: "ask", input: { q: 1 } }, "k1"), auth);
out.retry = await edge.handle(req({ agent: "ask", input: { q: 1 } }, "k1"), auth);
out.reuse = await edge.handle(req({ agent: "ask", input: { q: 2 } }, "k1"), auth);
out.body_principal = await edge.handle(req({ agent: "ask", input: {}, principal: "user:ceo" }), auth);
out.unauth = await edge.handle({ method: "POST", path: "/v1/runs", headers: {}, body: {} }, auth);
out.halted = await edge.handle(req({ agent: "halted", input: {} }), auth);
out.broke = await edge.handle(req({ agent: "broke", input: {} }), auth);
out.inline = await edge.handle(req({ agent: "ask", input: {}, wait_s: 5 }), auth);
const before = created.length;
const many = await Promise.all(Array.from({ length: 50 }, () =>
  edge.handle(req({ agent: "ask", input: { q: 9 } }, "same"), auth)));
out.concurrent_ids = [...new Set(many.map(r => r.body.id))].length;
out.concurrent_created = created.length - before;
out.created = before;
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node") and shutil.which("tsc"), "needs node and tsc")
class Edge(unittest.TestCase):
    def test_the_edge_under_node(self):
        src = COMPANION / "agentplatform" / "api" / "edge.ts"
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["tsc", "--strict", "--target", "es2022", "--module", "es2022",
                            "--outDir", d, str(src)], check=True, capture_output=True)
            Path(d, "package.json").write_text('{"type": "module"}')
            Path(d, "t.mjs").write_text(NODE_TEST)
            out = json.loads(subprocess.run(["node", "t.mjs"], cwd=d, check=True,
                                            capture_output=True, text=True).stdout)
        self.assertEqual((out["first"]["status"], out["retry"]["body"]["id"]),
                         (202, out["first"]["body"]["id"]))            # a retry: the same run
        self.assertEqual(out["reuse"]["status"], 422)
        self.assertEqual(out["body_principal"]["status"], 400)
        self.assertEqual(out["unauth"]["status"], 401)
        self.assertEqual(out["halted"]["status"], 503)
        self.assertEqual((out["broke"]["status"], out["broke"]["headers"]["retry-after"]), (429, "3600"))
        self.assertEqual((out["inline"]["status"], out["inline"]["body"]["result"]), (200, "done"))
        self.assertEqual(out["created"], 2)                            # k1 once, inline once
        self.assertEqual((out["concurrent_ids"], out["concurrent_created"]), (1, 1))  # 77.3

    def test_the_printed_route_is_the_edges(self):
        import re
        text = next((COMPANION.parent / "manuscript").glob("ch103_*.md")).read_text()
        printed = re.search(r"```typescript\n(.*?)```", text, re.S).group(1)
        squash = lambda s: re.sub(r"\s+", " ", s).strip()
        self.assertIn(squash(printed), squash((COMPANION / "agentplatform/api/edge.ts").read_text()))


if __name__ == "__main__":
    unittest.main()
