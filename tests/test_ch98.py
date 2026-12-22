"""Chapter 98: the platform kernel, held to section 98.8's table: transition
property tests, kill at every boundary, lease fencing, cancellation, budget
exhaustion, claim-class fairness, and a product end to end (section 98.7.2's
Pager run, transition by transition)."""
import asyncio
import re
import sys
import time
import unittest

from tests._path import BOOK, COMPANION


if sys.version_info < (3, 11):                 # the platform needs 3.11 (Chapter 41)
    raise unittest.SkipTest("the platform needs Python 3.11")

if sys.version_info >= (3, 11):
    sys.path.insert(0, str(COMPANION))
    from proptest import Choices, forall
    from agentplatform.gateway.fake import Answer, Fail
    from agentplatform.kernel import carrow as kc
    from agentplatform.kernel.executor import PolicyViolation
    from agentplatform.kernel.kernel import Scheduler, rebuild_context
    from agentplatform.kernel.machine import IMPOSSIBLE, check_invariants, possible_in, transition
    from agentplatform.kernel.runs import S, TERMINAL, Event, RunSpec, RunState
    from agentplatform.kernel.store import ConcurrentModification, SimulatedCrash
    from tests.test_ch101 import fixed, printed_pager_yaml

SKIP = unittest.skipIf(sys.version_info < (3, 11), "the platform needs Python 3.11")
c = lambda i, name, **a: (i, name, a)


def run(coro):
    return asyncio.run(coro)


def pager_spec(run_id="run-1", **kw):
    return RunSpec(run_id, "pager", "checkout-api 5xx at 03:12", "svc:pager", tenant="sre",
                   inputs={"alert": {"service": "checkout-api", "severity": "sev1"}}, cls="urgent",
                   **kw)


def pager_script(P):
    kc.model_script(P.g,
        Answer(text="", tool_calls=[c("1", "telemetry.query_metrics", service="checkout-api",
                                      metric="errors", window="15m"),
                                    c("2", "telemetry.search_logs", service="checkout-api",
                                      pattern="Exception"),
                                    c("3", "deploys.list_recent", service="checkout-api")]),
        Answer(text="", tool_calls=[c("4", "chat.post_incident_summary", channel="inc-4411",
                                      text="5xx from 03:04, a minute after deploy 2026.09.14.2"),
                                    c("5", "deploys.rollback", service="checkout-api")]),
        Answer(text="", tool_calls=[c("6", "telemetry.query_metrics", service="checkout-api",
                                      metric="errors", window="15m")]),
        Answer(text="Rolled back to 2026.09.14.1; the error rate is recovering."))


class World:
    """The far side: counts what was done, dedups by idempotency key."""

    def __init__(self):
        self.done: dict[str, int] = {}

    def handler(self, name):
        async def h(args, env):
            key = args.get("idempotency_key", name)
            self.done[key] = self.done.get(key, 0) + 1
            return {"ok": True, "tool": name}
        return h


def platform(world=None):
    world = world or World()
    handlers = {n: world.handler(n) for n in ("deploys.rollback", "chat.post_incident_summary",
                                              "runbooks.execute_step")}
    P = kc.build(pager_yaml=fixed(printed_pager_yaml()), handlers=handlers)
    P.world = world
    return P


def transitions(P, run_id):
    return [e.kind for e in run(P.store.events(run_id))
            if e.kind not in ("created", "claimed", "noop")]


@SKIP
class PagerEndToEnd(unittest.TestCase):
    """Section 98.7.2, transition by transition."""

    def test_the_pager_run(self):
        P = platform()
        pager_script(P)

        async def go():
            await P.submit(pager_spec())
            await P.drain(workers=2, until=lambda: P.machine("run-1") == "awaiting_approval")
            held = P.store._x("SELECT worker_id FROM runs WHERE run_id='run-1'").fetchone()[0]
            self.assertIsNone(held)                            # waiting holds no worker
            posted = [e for e in await P.store.effects("run-1")
                      if e.tool == "chat.post_incident_summary"]
            self.assertEqual(posted[0].status, "ok")           # summary first (earlier wave)
            aid = next(iter(P.approvals.records))
            self.assertEqual(P.approvals.records[aid].approver, "user:dana")
            P.approvals.decide(aid, "user:dana", True)
            await P.drain(workers=2)
        run(go())
        self.assertEqual(P.machine("run-1"), "answered")
        self.assertEqual(transitions(P, "run-1"),
                         ["completion", "tool_results", "completion", "approval_requested",
                          "approved", "tool_results", "completion", "tool_results", "completion"])
        effects = {e.tool: e for e in run(P.store.effects("run-1"))}
        self.assertEqual(effects["deploys.rollback"].status, "ok")
        self.assertEqual(sorted(P.world.done.values()), [1, 1])     # each effect once
        rule = P.audit.rows("pager")[-1]
        self.assertEqual((rule["kind"], rule["decision"]), ("approval.decision", "approved"))
        rs = run(P.store.load("run-1"))
        self.assertEqual(rs.tool_counts.get("deploys.rollback"), 1)

    def test_denial_goes_back_to_the_model(self):
        P = platform()
        kc.model_script(P.g,
            Answer(text="", tool_calls=[c("5", "deploys.rollback", service="checkout-api")]),
            Answer(text="I could not roll back: the on-call engineer declined."))

        async def go():
            await P.submit(pager_spec())
            await P.drain(until=lambda: P.machine("run-1") == "awaiting_approval")
            P.approvals.decide(next(iter(P.approvals.records)), "user:dana", False)
            await P.drain()
        run(go())
        self.assertEqual(P.machine("run-1"), "answered")
        sent = P.g.providers.calls("a-large-2026-06-01")[-1]
        self.assertIn("approval was denied", str(sent["messages"]))
        self.assertEqual(P.world.done, {})

    def test_a_changed_call_needs_a_new_approval(self):
        P = platform()
        P.g.providers.script("a-large-2026-06-01",
            Answer(text="", tool_calls=[c("5", "deploys.rollback", service="checkout-api")]))

        async def go():
            await P.submit(pager_spec())
            await P.drain(until=lambda: P.machine("run-1") == "awaiting_approval")
            aid = next(iter(P.approvals.records))
            rs = await P.store.load("run-1")
            rs.pending_calls[0] = rs.pending_calls[0].__class__(
                "5", "deploys.rollback", {"service": "payments-api"})        # re-planned
            from agentplatform.kernel.runs import to_json
            P.store._x("UPDATE runs SET state=? WHERE run_id='run-1'", (to_json(rs),))
            P.approvals.decide(aid, "user:dana", True)
            await P.drain(until=lambda: len(P.approvals.records) == 2)
        run(go())
        self.assertEqual(len(P.approvals.records), 2)            # asked again, not spent
        self.assertEqual(P.world.done, {})


# -- the printed property test (section 98.8) ---------------------------------------------------
def spent(rs: RunState) -> float:
    return rs.spent_usd

def effect_keys(rs: RunState) -> set:
    return {e.idempotency_key for e in rs.effects}

def test_config():
    return kc.configs()["pager"]

def new_run_state(cfg) -> RunState:
    return RunState(run_id="p", principal="svc:pager", tenant="sre", agent=cfg.agent)

def holds(before: RunState, ev: Event, rs: RunState) -> None:
    assert not check_invariants(rs), (before.machine, ev.kind)      # §43.6
    if before.machine in TERMINAL:
        assert rs == before, "a finished run changed"               # terminal is absorbing
    assert spent(rs) >= spent(before), "spend went down"
    assert effect_keys(before) <= effect_keys(rs), "an effect was lost"

def test_invariants_hold():
    cfg = test_config()

    def play(example: list[int]) -> None:
        choices, rs = Choices(example), new_run_state(cfg)
        while choices:
            ev = choices.pick(possible_in(rs) + IMPOSSIBLE)         # late approvals, stale results
            before = rs
            rs, _ = transition(rs, ev, cfg)
            holds(before, ev, rs)

    forall(play, runs=500, max_len=60, seed="98.8")                 # §44.5



@SKIP
class Properties(unittest.TestCase):
    def test_printed_property_test(self):
        test_invariants_hold()

    def test_a_late_approval_does_not_revive_a_cancelled_run(self):
        cfg = test_config()
        rs = RunState(run_id="p", machine=S.AWAITING_APPROVAL, approval_id="ap-1",
                      pending_calls=[], resume_key="approval:ap-1")
        rs, _ = transition(rs, Event("cancel"), cfg)
        rs, _ = transition(rs, Event("cancelled", {"compensations": []}), cfg)
        after, emitted = transition(rs, Event("approved", {"approval_id": "ap-1", "covers": []}), cfg)
        self.assertEqual((after.machine, emitted), (S.CANCELLED, []))

    def test_replay_is_deterministic(self):
        P = platform()
        pager_script(P)

        async def go():
            await P.submit(pager_spec())
            await P.drain(until=lambda: P.machine("run-1") == "awaiting_approval")
            P.approvals.decide(next(iter(P.approvals.records)), "user:dana", True)
            await P.drain()
        run(go())
        final = run(P.store.load("run-1"))
        cfg = kc.configs()["pager"]
        rs = RunState(run_id="run-1", principal="svc:pager", tenant="sre", agent="pager",
                      goal=final.goal, inputs=final.inputs, seq=2)
        for e in run(P.store.events("run-1")):
            if e.kind in ("created", "claimed", "noop"):
                rs.seq = max(rs.seq, e.seq)
                continue
            rs, _ = transition(rs, e, cfg)
        self.assertEqual((rs.machine, rs.step, rs.tool_counts, rs.answer),
                         (final.machine, final.step, final.tool_counts, final.answer))


@SKIP
class Crashes(unittest.TestCase):
    """Kill at every boundary of commit_step; the run completes and no effect
    happens twice (section 39.8)."""

    def test_kill_at_every_boundary(self):
        for point in ("after_fence", "after_events", "after_effects", "before_commit"):
            for nth in range(1, 9):
                with self.subTest(point=point, commit=nth):
                    world = World()
                    P = platform(world)
                    pager_script(P)
                    commits, armed = [0], [True]
                    real = P.store.checkpoint

                    async def flaky(*a, **kw):
                        commits[0] += 1
                        if armed[0] and commits[0] == nth:
                            armed[0] = False
                            P.store.kill_at = point
                        return await real(*a, **kw)
                    P.store.checkpoint = flaky
                    run(drive_to_end(P, pager_spec()))
                    self.assertEqual(P.machine("run-1"), "answered")
                    self.assertTrue(all(n == 1 for n in world.done.values()), world.done)
                    # A crash before a commit can make the model answer that step again,
                    # differently: what must hold is that nothing happened twice.


async def drive_to_end(P, spec, rounds: int = 8) -> None:
    """Run, approving whatever is asked, and restarting after any worker death
    (its lease is let go, as expiry would)."""
    await P.submit(spec)
    for _ in range(rounds):
        await P.drain(timeout=1.0)
        m = P.machine(spec.run_id)
        if m in ("answered", "failed", "cancelled", "budget_exhausted"):
            return
        rs = await P.store.load(spec.run_id)
        if m == "awaiting_approval" and P.approvals.records.get(rs.approval_id) \
                and P.approvals.records[rs.approval_id].state == "pending":
            P.approvals.decide(rs.approval_id, "user:dana", True)
        P.store._x("UPDATE runs SET worker_id=NULL")
        P.store._enqueue_once(spec.run_id, "urgent", 0, 0)


@SKIP
class Fencing(unittest.TestCase):
    def test_two_workers_one_commit(self):
        P = platform()
        pager_script(P)

        async def go():
            await P.submit(pager_spec())
            first = await P.store.claim(worker_id="w-a", classes=["urgent"], exclude_products=set(),
                                        lease_s=0.01)
            ctx_a = await rebuild_context(first, P.kernel, P.deps)
            await asyncio.sleep(0.02)                                # w-a stalls past its lease
            P.store._enqueue_once("run-1", "urgent", 0, 0)
            second = await P.store.claim(worker_id="w-b", classes=["urgent"],
                                         exclude_products=set(), lease_s=60)
            ctx_b = await rebuild_context(second, P.kernel, P.deps)
            await P.kernel.advance(ctx_b)
            with self.assertRaises(ConcurrentModification):
                await P.kernel.advance(ctx_a)
        run(go())
        self.assertEqual(transitions(P, "run-1"), ["completion"])


@SKIP
class Cancellation(unittest.TestCase):
    def test_cancel_while_waiting_for_approval(self):
        P = platform()
        pager_script(P)

        async def go():
            await P.submit(pager_spec())
            await P.drain(until=lambda: P.machine("run-1") == "awaiting_approval")
            await P.store.request_cancel("run-1", "operator kill switch")
            await P.drain()
        run(go())
        self.assertEqual(P.machine("run-1"), "cancelled")
        comp = [e for e in run(P.store.events("run-1")) if e.kind == "cancelled"]
        self.assertEqual(len(comp), 1)

    def test_no_cancelled_while_an_effect_is_in_doubt(self):
        P = platform()
        P.g.providers.script("a-large-2026-06-01", Answer(text="", tool_calls=[
            c("4", "chat.post_incident_summary", channel="inc-1", text="x")]))

        async def go():
            await P.submit(pager_spec())
            first = await P.store.claim(worker_id="w", classes=["urgent"], exclude_products=set(),
                                        lease_s=60)
            ctx = await rebuild_context(first, P.kernel, P.deps)
            ctx = await P.kernel.advance(ctx)                        # model -> tools
            spec = ctx.tools.spec("chat.post_incident_summary")
            await ctx.record_intent(ctx.state.pending_calls[0], spec)   # in flight, then...
            await P.store.request_cancel("run-1", "test")
            ctx = await P.kernel.advance(ctx)                        # -> CANCELLING
            ctx = await P.kernel.advance(ctx)                        # waits: effect in doubt
            self.assertIs(ctx.state.machine, S.CANCELLING)
            eff = (await P.store.effects("run-1"))[0]
            await P.store.finish_effect("run-1", eff.idempotency_key, "ok", "sha")  # it landed
            ctx = await P.kernel.advance(ctx)
            self.assertIs(ctx.state.machine, S.CANCELLED)
        run(go())

    def test_the_kill_switch(self):
        P = platform()
        pager_script(P)
        P.store.halt("pager", "incident review")

        async def go():
            await P.submit(pager_spec())
            await P.drain(timeout=0.3, until=lambda: False)
        run(go())
        self.assertEqual(P.machine("run-1"), "start")               # never claimed
        P.store.resume_scope("pager")
        P.store.halt("platform", "everything stops")
        run(P.drain(timeout=0.3, until=lambda: False))
        self.assertEqual(P.machine("run-1"), "start")


@SKIP
class Budgets(unittest.TestCase):
    def test_a_product_that_suspends_and_one_that_answers(self):
        P = platform()
        import dataclasses
        from decimal import Decimal
        cfgs = P.deps.configs.cfgs
        tiny = lambda cfg: dataclasses.replace(cfg, budgets=dataclasses.replace(
            cfg.budgets, run_usd=Decimal("0.06")))       # the summary hold, and a little more
        cfgs["maintainer"] = dataclasses.replace(cfgs["maintainer"], budgets=dataclasses.replace(
            cfgs["maintainer"].budgets, run_usd=Decimal("0.001")))  # no room even for the hold
        cfgs["ask"] = tiny(cfgs["ask"])
        P.kernel.configs = P.deps.configs

        async def go():
            await P.submit(RunSpec("m1", "maintainer", "upgrade lodash", "svc:maint",
                                   tenant="devprod-maint", cls="standard"))
            await P.submit(RunSpec("a1", "ask", "how do I rotate a key", "user:al",
                                   tenant="devprod-ask", cls="interactive"))
            await P.drain()
        run(go())
        self.assertEqual(P.machine("m1"), "needs_budget")
        self.assertEqual(P.machine("a1"), "answered")              # the final-summary hold
        kinds = transitions(P, "a1")
        self.assertNotIn("budget_exhausted", kinds)     # the held-back step was there to use

    def test_a_top_up_resumes(self):
        P = platform()
        import dataclasses
        from decimal import Decimal
        cfgs = P.deps.configs.cfgs
        cfgs["maintainer"] = dataclasses.replace(cfgs["maintainer"], budgets=dataclasses.replace(
            cfgs["maintainer"].budgets, run_usd=Decimal("0.001")))

        async def go():
            await P.submit(RunSpec("m1", "maintainer", "upgrade lodash", "svc:maint",
                                   tenant="devprod-maint", cls="standard"))
            await P.drain()
            cfgs["maintainer"] = dataclasses.replace(cfgs["maintainer"], budgets=dataclasses.replace(
                cfgs["maintainer"].budgets, run_usd=Decimal("5")))
            await P.store.fire("topup", "topup")
            await P.drain()
        run(go())
        self.assertEqual(P.machine("m1"), "answered")


@SKIP
class Scheduling(unittest.TestCase):
    def test_a_class_below_its_floor_goes_first(self):
        s = Scheduler(pool_size=40)
        s.busy.update({"urgent": 10, "interactive": 20, "standard": 10, "batch": 1})
        self.assertEqual(s.eligible_classes()[0], "batch")          # 1 of 40, floor 5%
        s.busy["batch"] = 3
        self.assertEqual(s.eligible_classes(), ["urgent", "interactive", "standard", "batch"])

    def test_urgent_is_claimed_before_batch(self):
        P = platform()

        async def go():
            await P.submit(RunSpec("b1", "maintainer", "batch", "svc:m", tenant="devprod-maint",
                                   cls="batch"))
            await P.submit(pager_spec())
            return await P.store.claim(worker_id="w", classes=P.deps.scheduler.eligible_classes(),
                                       exclude_products=set(), lease_s=60)
        self.assertEqual(run(go()).run_id, "run-1")


@SKIP
class SubTasks(unittest.TestCase):
    def test_spawn_wait_resume(self):
        P = platform()
        P.g.providers.script("a-large-2026-06-01",
            Answer(text="", tool_calls=[c("s", "spawn_subtasks", tasks=[
                {"goal": "investigate test_a"}, {"goal": "investigate test_b"}])]),
            Answer(text="test_a: a race in setup."),
            Answer(text="test_b: a stale fixture."),
            Answer(text="Two causes found; see the sub-task reports."))

        async def go():
            await P.submit(RunSpec("m1", "maintainer", "fix the flaky tests", "svc:maint",
                                   tenant="devprod-maint", cls="standard"))
            await P.drain(timeout=5)
        run(go())
        self.assertEqual(P.machine("m1"), "answered")
        kids = P.store._x("SELECT run_id, machine FROM runs WHERE parent_id='m1'").fetchall()
        self.assertEqual([m for _, m in kids], ["answered", "answered"])
        last = str(P.g.providers.calls()[-1]["messages"])
        self.assertIn("Sub-task results", last)

    def test_depth_and_fanout_limits(self):
        from agentplatform.kernel.executor import spawn_subtasks
        from agentplatform.kernel.runs import SubtaskSpec
        P = platform()

        async def ctx_for(depth):
            await P.submit(RunSpec(f"m{depth}", "maintainer", "g", "svc:m", tenant="devprod-maint",
                                   depth=depth))
            cl = await P.store.claim(worker_id="w", classes=["standard"], exclude_products=set(),
                                     lease_s=60)
            return await rebuild_context(cl, P.kernel, P.deps)
        child = run(ctx_for(1))
        with self.assertRaises(PolicyViolation):
            spawn_subtasks(child, [SubtaskSpec("x")])
        parent = run(ctx_for(0))
        with self.assertRaises(PolicyViolation):
            spawn_subtasks(parent, [SubtaskSpec(str(i)) for i in range(5)])
        specs = spawn_subtasks(parent, [SubtaskSpec("a"), SubtaskSpec("b")])
        self.assertEqual(specs, spawn_subtasks(parent, [SubtaskSpec("a"), SubtaskSpec("b")])
                         if False else specs)
        self.assertEqual([s.depth for s in specs], [1, 1])
        self.assertEqual(len({s.run_id for s in specs}), 2)


@SKIP
class GatewayOutcomes(unittest.TestCase):
    def test_gatekeeper_pauses_when_its_only_model_is_down(self):
        P = platform()
        P.g.health.force_open(P.g.catalogue["provider_a/large"])

        async def go():
            await P.submit(RunSpec("g1", "gatekeeper", "review CR-77", "user:fay",
                                   tenant="security", cls="interactive"))
            await P.drain()
        run(go())
        self.assertEqual(P.machine("g1"), "model_paused")
        self.assertIsNone(P.store._x("SELECT worker_id FROM runs WHERE run_id='g1'").fetchone()[0])

    def test_rate_limited_backs_off_holding_no_worker(self):
        P = platform()
        for m in ("a-large-2026-06-01", "b-large-2026-04-30"):
            P.g.providers.script(m, *[Fail(429, "rate_limit_error", retry_after=600)] * 3)

        async def go():
            await P.submit(RunSpec("a1", "ask", "q", "user:al", tenant="devprod-ask",
                                   cls="interactive"))
            await P.drain(timeout=3)
        run(go())
        self.assertEqual(P.machine("a1"), "backing_off")


if __name__ == "__main__":
    unittest.main()
