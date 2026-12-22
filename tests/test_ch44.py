"""Chapter 44: the tests the chapter prints, and the things they found.

Table-driven tool tests, properties of the context assembler, the contract
between a tool's schema and its handler, a corpus of responses that are not
completions, record and replay, properties over the whole runtime, incident
replay, a fake far side that misbehaves on a seed, and a token baseline.
"""
import json
import os
import pathlib
import random
import statistics
import tempfile
import time
import unittest

from tests import _path  # noqa: F401
from tests._path import COMPANION
import durable
import fakes
import model
import regress
from agent import call_fingerprint
from context import RESERVE, PrefixWatcher, make_assembler
from contract import binds, disagreements, generate_invalid, generate_valid, violations
from durable import (Capability, Effect, Gateway, RunState, RunStatus, SimplePolicy, ToolPlane,
                     idempotency_key, load)
from fakes import FixtureMissing, FixtureStale, Recorder, ReplayTransport, prompt_sha256
from machine import RunState as MachineState, S
from model import (Completion, MalformedToolCall, Message, ParseFailed, ProviderA, ToolCall,
                   Total, parse_model_output)
from proptest import Choices, Falsified, forall, shrink
from queues import Tenants, Timers, WorkerConfig, WorkerDeps, dead_letters, worker_loop
from reliability import (Escalations, GuardedPlane, HealthView, Reliability, audit, check_invariants,
                         reliable)
from scheduler import SchedConfig, Scheduler
from store import SqliteStateStore
from tools import Tool, ToolRegistry, Transient
from all_tools import every_tool, registries
from codebase_tools import ORDERS_SERVICE, make_registry
from flaky import Unreliable, unreliable
from policies import from_transcript
from sim import Sim
from support_desk import GOAL, World, _reply, make_tools, refund_agent

GOLDEN = COMPANION / "tests" / "golden"
UPDATE = bool(os.environ.get("UPDATE_GOLDEN"))


def cap_for(registry: ToolRegistry, run_id: str = "r") -> Capability:
    return Capability(run_id, "tester", frozenset(t.name for t in registry.all()),
                      frozenset(), {}, 1e12)


# ---------------------------------------------------------------------------
# 44.2: one table per tool
# ---------------------------------------------------------------------------
def gives(contains: str):
    return lambda out: not out.startswith("ERROR") and contains in out


def refused_by_schema(why: str):
    return lambda out: out.startswith("ERROR read_file was not called") and why in out


def failed(kind: str):
    return lambda out: out.startswith(f"ERROR: {kind}")


def at_most(lines: int):
    return lambda out: not out.startswith("ERROR") and len(out.splitlines()) <= lines


CASES = [
    # arguments                                what must be true of the result
    ({"path": "api/orders.py"},                gives(contains="def order_view")),
    ({"path": "../../etc/passwd"},             failed("PermissionError")),
    ({"path": "api/missing.py"},               failed("FileNotFoundError")),
    ({"path": "big/table.py"},                 at_most(lines=200)),
    ({"path": "big/table.py", "end": 5_000},   at_most(lines=5_000)),
    ({},                                       refused_by_schema("missing 'path'")),
    ({"path": "api/orders.py", "start": "1"},  refused_by_schema("'start' should be integer")),
    ({"path": "api/orders.py", "lines": 20},   refused_by_schema("unknown argument 'lines'")),
]


class Handlers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import shutil
        cls.dir = tempfile.TemporaryDirectory()
        root = pathlib.Path(cls.dir.name) / "repo"
        shutil.copytree(ORDERS_SERVICE, root)
        (root / "big").mkdir()
        (root / "big" / "table.py").write_text(
            "\n".join(f"ROW_{i} = {i}" for i in range(5_000)) + "\n", encoding="utf-8")
        cls.registry = make_registry(root)
        cls.plane = ToolPlane(cls.registry, effects={t.name: Effect(Effect.READ)
                                                     for t in cls.registry.all()})

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_read_file(self):
        for args, expect in CASES:
            with self.subTest(args=args):
                out = self.plane.execute(ToolCall("c", "read_file", args), cap_for(self.registry))
                self.assertTrue(expect(out), out[:200])

    def test_a_missing_file_is_not_something_to_retry(self):
        """Row three, for the subtler reason: the failure's class decides
        whether the runtime repeats the call (24.1)."""
        calls = []
        real = self.registry["read_file"].handler

        def counted(**args):
            calls.append(args)
            return real(**args)
        registry = ToolRegistry([Tool("read_file", "r", self.registry["read_file"].schema, counted)])
        plane = GuardedPlane(ToolPlane(registry, effects={"read_file": Effect(Effect.READ)}),
                             Reliability(sleep=lambda s: None))
        out = plane.execute(ToolCall("c", "read_file", {"path": "api/missing.py"}),
                            cap_for(registry))
        self.assertTrue(out.startswith("ERROR: FileNotFoundError"))
        self.assertEqual(len(calls), 1)                      # once, and not three times

    def test_the_key_and_the_fingerprint_are_stable(self):
        a = ToolCall("call_3_0", "send_email", {"to": "dana@example.com", "subject": "Refund"})
        b = ToolCall("call_3_0", "send_email", {"subject": "Refund", "to": "dana@example.com"})
        self.assertEqual(idempotency_key("r", a), idempotency_key("r", b))   # argument order
        self.assertEqual(call_fingerprint(a), call_fingerprint(b))
        again = ToolCall("call_4_0", a.name, a.arguments)                    # asked for twice
        self.assertNotEqual(idempotency_key("r", a), idempotency_key("r", again))
        self.assertEqual(call_fingerprint(a), call_fingerprint(again))


# ---------------------------------------------------------------------------
# 44.2.1: the assembler is a function, so test it as one
# ---------------------------------------------------------------------------
def state_on_step(step: int, result_chars: int = 6_000, told: str | None = None) -> MachineState:
    msgs = [Message("system", "You are the codebase agent."),
            Message("user", "Find why /orders returns 500 for a customer with no address.")]
    for i in range(1, step + 1):
        msgs.append(Message("assistant", None, [ToolCall(f"c{i}", "read_file",
                                                         {"path": f"src/module_{i}.py"})]))
        body = "\n".join(f"{n}: {random.Random(i * 1_000 + n).getrandbits(160):040x}"
                         for n in range(result_chars // 45))
        msgs.append(Message("tool", body, tool_call_id=f"c{i}"))
        if told and i == max(1, step // 2):
            msgs.append(Message("user", told))
    return MachineState(run_id="r", state=S.AWAITING_MODEL, step=step, messages=msgs)


STATES = [state_on_step(step, size) for step in (1, 2, 5, 13, 40, 80) for size in (300, 6_000, 60_000)]
WINDOW = 128_000


class Assembly(unittest.TestCase):
    def setUp(self):
        self.assemble = make_assembler().assemble

    def test_budget_is_never_exceeded(self):
        for state in STATES:                          # a corpus of run states
            ctx = self.assemble(state, window=WINDOW)
            self.assertLessEqual(ctx.token_count, WINDOW - RESERVE, state.step)

    def test_what_the_run_was_told_survives(self):
        told = "A person has answered your request for help: use the staging database."
        for step in (2, 13, 40, 80):
            ctx = self.assemble(state_on_step(step, 60_000, told=told), window=WINDOW)
            self.assertIn("use the staging database", ctx.messages[-1].content, step)

    def test_prefix_is_stable_under_suffix_change(self):
        watcher = PrefixWatcher()
        for step in range(1, 30):
            ctx = self.assemble(state_on_step(step), window=WINDOW)
            static = ctx.messages[0].content + ctx.messages[1].content.split("## progress")[0]
            self.assertIsNone(watcher.check(static, step))   # section 30.7.3

    def test_assembling_twice_gives_the_same_bytes(self):
        for state in STATES:
            a, b = self.assemble(state, window=WINDOW), self.assemble(state, window=WINDOW)
            self.assertEqual(a.messages, b.messages)
            self.assertEqual(a.prefix_hash, b.prefix_hash)

    def test_a_window_the_budgets_were_not_fitted_for_is_refused(self):
        """Not truncated to fit, and not sent to be rejected by the
        provider: refused where the budget is built (30.2.3)."""
        with self.assertRaises(ValueError):
            self.assemble(state_on_step(20), window=64_000)


# ---------------------------------------------------------------------------
# 44.3: what a tool says it takes, and what it takes
# ---------------------------------------------------------------------------
class Contracts(unittest.TestCase):
    def test_schema_and_handler_agree(self):
        for fixture, tool in every_tool():
            with self.subTest(fixture=fixture, tool=tool.name):
                for args in generate_valid(tool.schema, n=50):        # schema says yes
                    self.assertEqual(violations(tool.schema, args), [])
                    self.assertTrue(binds(tool, args),
                                    f"schema permits {args}, handler cannot take it")
                for why, args in generate_invalid(tool.schema, n=50):  # schema says no
                    self.assertTrue(violations(tool.schema, args),
                                    f"schema forbids {why}, validator accepts {args}")
                self.assertEqual(disagreements(tool), [])

    def test_there_are_tools_to_check(self):
        counts = {name: len(reg.all()) for name, reg in registries().items()}
        self.assertGreaterEqual(sum(counts.values()) - counts.get("workbench", 0), 38, counts)

    def test_what_the_schema_forbids_never_reaches_the_handler(self):
        """The validator is the schema, and it stands in front of every
        handler. Before this test existed nothing did."""
        reached = []
        world = World()
        inner = make_tools(world)
        spied = ToolRegistry([Tool(t.name, t.description, t.schema,
                                   lambda _t=t, **a: reached.append(_t.name) or _t.handler(**a))
                              for t in inner.registry.all()])
        plane = ToolPlane(spied, inner.effects, inner.verifiers)
        for tool in spied.all():
            for why, args in generate_invalid(tool.schema, n=20):
                out = plane.execute(ToolCall("c", tool.name, args), cap_for(spied))
                self.assertTrue(out.startswith(f"ERROR {tool.name} was not called"), (why, out))
        self.assertEqual(reached, [])
        self.assertEqual(world.applied, [])
        out = plane.execute(ToolCall("c", "create_refund",
                                     {"order_id": "ord_1001", "amount_cents": "all of it"}),
                            cap_for(spied), idempotency_key="k")
        self.assertIn("'amount_cents' should be integer, got str", out)
        self.assertEqual(world.refunds, {})

    def test_the_generators_generate_what_they_say(self):
        schema = {"type": "object", "additionalProperties": False, "required": ["a"],
                  "properties": {"a": {"type": "string"}, "n": {"type": "integer"},
                                 "mode": {"enum": ["fast", "slow"]}}}
        self.assertTrue(all(not violations(schema, x) for x in generate_valid(schema, 200)))
        bad = list(generate_invalid(schema, 200))
        self.assertTrue(all(violations(schema, x) for _, x in bad))
        self.assertEqual({why.split(" ")[0] for why, _ in bad} >= {"missing", "an"}, True)
        self.assertEqual(list(generate_invalid({"type": "object"}, 5)), [])     # forbids nothing

    def test_tool_block_snapshot(self):
        for fixture, registry in registries().items():
            with self.subTest(fixture=fixture):
                rendered = json.dumps(registry.definitions(), indent=1, sort_keys=True) + "\n"
                golden = GOLDEN / f"tools.{fixture.replace(', ', '-').replace(' ', '_')}.json"
                if UPDATE or not golden.exists():
                    golden.write_text(rendered, encoding="utf-8")
                self.assertEqual(
                    rendered, golden.read_text(encoding="utf-8"),
                    f"the tool block of {fixture!r} changed. That is a prompt change: it "
                    f"alters behaviour and empties the prefix cache (30.7.3). If it is meant, "
                    f"run the tests with UPDATE_GOLDEN=1 and review the diff of {golden.name}.")


# ---------------------------------------------------------------------------
# 44.4: the model, scripted, replayed, and garbled
# ---------------------------------------------------------------------------
MALFORMED = sorted(p for p in (COMPANION / "fixtures" / "malformed").iterdir()
                   if p.suffix in (".json", ".txt"))


class Garbage(unittest.TestCase):
    def test_parser_never_raises(self):
        self.assertGreaterEqual(len(MALFORMED), 25)
        for path in MALFORMED:
            with self.subTest(shape=path.stem):
                result = parse_model_output(path.read_text(encoding="utf-8"))
                self.assertIsInstance(result, (Completion, ParseFailed))   # never an exception
                self.assertIsInstance(result, ParseFailed, "this shape is not usable")
                self.assertTrue(result.why)

    def test_what_chapter_9s_decode_does_with_the_same_corpus(self):
        """The reason parse_model_output exists. decode() was written for a
        response of the right shape with bad arguments in it; of twenty-five
        shapes that are not that, it handles six."""
        seen = {"MalformedToolCall": 0, "another exception": 0, "not JSON": 0,
                "a Completion that is not one": 0}
        for path in MALFORMED:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                seen["not JSON"] += 1
                continue
            try:
                ProviderA().decode(raw)
                seen["a Completion that is not one"] += 1
            except MalformedToolCall:
                seen["MalformedToolCall"] += 1
            except Exception:
                seen["another exception"] += 1
        self.assertEqual(seen, {"MalformedToolCall": 6, "another exception": 11, "not JSON": 3,
                                "a Completion that is not one": 5})

    def test_a_total_adapter_raises_one_thing_or_nothing(self):
        adapter = Total(ProviderA())
        good = _reply(1, [("lookup_order", {"order_id": "ord_1001"})])
        self.assertEqual(adapter.decode(good).message.tool_calls[0].name, "lookup_order")
        for path in MALFORMED:
            if path.suffix != ".json":
                continue
            with self.subTest(shape=path.stem), self.assertRaises(MalformedToolCall):
                adapter.decode(json.loads(path.read_text(encoding="utf-8")))


class Unusable(unittest.TestCase):
    """What the runtime does when the model's answer cannot be used: asks
    again, and after three in a row gives the run to a person. It is not a
    dead letter, because nothing about the runtime is broken."""

    def run_with(self, garbled: int):
        model.clear_routes()
        store, world = SqliteStateStore(), World()
        said = {"n": 0}
        bad = json.loads((COMPANION / "fixtures" / "malformed" / "truncated_arguments.json")
                         .read_text(encoding="utf-8"))

        def policy(messages):
            said["n"] += 1
            return bad if said["n"] <= garbled else from_transcript(refund_agent)(messages)
        fakes.use(fakes.PolicyTransport(policy), prefix="garble")
        plane = make_tools(world)
        timers = Timers(store)
        rel = Reliability(escalations=Escalations(store, timers), sleep=lambda s: None)
        deps = reliable(durable.Deps(store=store, tools=plane, gateway=Gateway("garble"),
                                     policy=SimplePolicy(plane, on_decision=store.fire)), rel)
        store.create(RunState.new("r", goal=GOAL, principal="support"))
        for _ in range(6):
            worker_loop(WorkerConfig("w", lease_s=600.0), WorkerDeps(
                store=store, agent=deps, scheduler=Scheduler(store, SchedConfig(50)),
                tenants=Tenants(store, pool_size=2), shutdown=regress._UntilIdle()))
        return store, world, said["n"]

    def test_two_unusable_answers_cost_two_more_asks(self):
        store, world, asked = self.run_with(garbled=2)
        state = load(store, "r")
        self.assertEqual((state.status, state.step), (RunStatus.COMPLETED, 4))
        self.assertEqual(asked, 6)                           # four turns and two repeats
        self.assertEqual(len(world.refunds), 1)

    def test_an_answer_nobody_could_use_is_still_paid_for(self):
        """The provider generated it and billed for it. The run is charged
        in the transition that sends it away, so the charge is in the log."""
        store, _, _ = self.run_with(garbled=2)
        state, events = load(store, "r"), store.events("r")
        billed = [e.payload["billed"] for e in events if e.kind == "rate_limited"]
        self.assertEqual(len(billed), 2)
        self.assertTrue(all(b.input_tokens > 0 for b in billed))
        turns = sum(e.payload["input_tokens"] for e in events if e.kind == "completion")
        self.assertEqual(state.budget_spent.input_tokens,
                         turns + sum(b.input_tokens for b in billed))
        self.assertTrue(audit(store, "r"))                   # and the log folds to it

    def test_three_in_a_row_is_a_person_and_not_a_dead_letter(self):
        store, world, asked = self.run_with(garbled=99)
        state = load(store, "r")
        self.assertEqual(state.status, RunStatus.SUSPENDED)
        self.assertIn("could not be used, 3 time(s) running", state.resume.reason)
        self.assertEqual(asked, 3)
        self.assertEqual(dead_letters(store), [])
        self.assertEqual(check_invariants(state), [])
        # All three were paid for: two on the transitions that asked again,
        # the third on the event that parked the run.
        events = store.events("r")
        billed = sum(e.payload["billed"].input_tokens for e in events if e.kind == "rate_limited")
        self.assertGreater(billed, 0)
        self.assertGreater(state.budget_spent.input_tokens, billed)
        self.assertTrue(audit(store, "r"))
        self.assertIsNone(store.row("r")["worker_id"])       # parked: nobody holds it


class Replay(unittest.TestCase):
    """Record once, replay for ever, and be told when it has gone stale."""

    def record(self):
        model.clear_routes()
        recorder = Recorder(fakes.PolicyTransport(from_transcript(refund_agent)),
                            clock=lambda: 1_775_127_859.0)
        model.register("provider/model@2026-03", Total(ProviderA()), recorder)
        return recorder, self.run_refund("provider/model@2026-03")

    def run_refund(self, model_name: str):
        store, world = SqliteStateStore(), World()
        plane = make_tools(world)
        deps = durable.Deps(store=store, tools=plane, gateway=Gateway(model_name),
                            policy=SimplePolicy(plane, on_decision=store.fire))
        store.create(RunState.new("r", goal=GOAL, principal="support"))
        return durable.work(deps, "w", "r"), world

    def test_a_recorded_run_replays_without_a_model(self):
        recorder, (first, _) = self.record()
        self.assertEqual(len(recorder.fixtures), 4)
        line = json.loads(recorder.dump().splitlines()[0])
        self.assertEqual(sorted(line), ["fixture_id", "latency_ms", "model", "prompt_sha256",
                                        "recorded_at", "response", "usage"])
        self.assertEqual((line["fixture_id"], line["recorded_at"], line["model"]),
                         ("fx_0000", "2026-04-02T11:04:19Z", "provider/model@2026-03"))
        model.clear_routes()
        replayed = ReplayTransport.load(recorder.dump(), model="provider/model@2026-03")
        model.register("provider/model@2026-03", Total(ProviderA()), replayed)
        again, world = self.run_refund("provider/model@2026-03")
        self.assertEqual((again.status, again.answer), (first.status, first.answer))
        self.assertEqual(replayed.served, ["fx_0000", "fx_0001", "fx_0002", "fx_0003"])
        self.assertEqual(len(world.refunds), 1)

    def test_a_prompt_nobody_recorded_fails_loudly(self):
        recorder, _ = self.record()
        replayed = ReplayTransport(recorder.fixtures)
        request = {"model": "m", "messages": [{"role": "user", "content": "something new"}]}
        with self.assertRaises(FixtureMissing):
            replayed(request)
        self.assertNotEqual(prompt_sha256(request),
                            prompt_sha256({**request, "tools": [{"name": "x"}]}))

    def test_a_fixture_from_a_model_no_longer_in_use_fails_loudly(self):
        recorder, _ = self.record()
        model.clear_routes()
        stale = ReplayTransport(recorder.fixtures, model="provider/model@2026-09")
        model.register("provider/model@2026-09", Total(ProviderA()), stale)
        with self.assertRaises(FixtureStale):
            self.run_refund("provider/model@2026-09")


# ---------------------------------------------------------------------------
# 44.5: properties over everything that can happen to a run
# ---------------------------------------------------------------------------
class Properties(unittest.TestCase):
    REACHED = {"steps": 546, "effects": 377, "parked": 8, "crashes": 108, "finished": 110}

    def play(self, example: list[int]) -> Sim:
        model.clear_routes()
        return Sim(example).play()

    def test_properties(self):
        """Every generated sequence, held to all eight properties after
        every event. On failure the message carries the seed and a shrunk
        example; add it below as a named test."""
        forall(self.play, runs=120, max_len=120, seed="44.5")

    def test_an_error_in_answer_to_a_retry_is_not_believed(self):
        """Found by test_properties, 65th sequence of seed 0, shrunk to
        eleven choices and six events: a refund lands and its response is
        lost; the retry under the same key is refused; the model was told
        the refund had been refused."""
        sim = self.play([0, 921, 651, 841, 100, 15, 120, 746, 426, 0, 0])
        self.assertEqual(sim.trail[1:4], ["tool_fault create_refund lost", "say refund",
                                          "tool_fault create_refund refuse"])
        self.assertEqual(len(sim.world.refunds), 1)
        told = [sim.store.blobs.get(e.payload["sha256"]) for e in sim.store.events("r")
                if e.kind == "tool_result"]
        self.assertFalse(any("refused" in (t or "") for t in told))

    def test_the_sequences_go_somewhere(self):
        """A generator that is rejected at its first step tests nothing.
        Count what two hundred sequences reached."""
        reached = {"steps": 0, "effects": 0, "parked": 0, "crashes": 0, "finished": 0}
        for i in range(200):
            rng = random.Random(f"reach:{i}")
            sim = self.play([rng.randrange(1_000) for _ in range(rng.randint(1, 120))])
            state = load(sim.store, "r")
            reached["steps"] += state.step
            reached["effects"] += len(sim.world.applied)
            reached["parked"] += sum(e.kind == "parked" for e in sim.store.events("r"))
            reached["crashes"] += sum("(died)" in t for t in sim.trail)
            reached["finished"] += state.status in (RunStatus.COMPLETED, RunStatus.FAILED,
                                                    RunStatus.CANCELLED)
        self.assertEqual(reached, self.REACHED, "the generator changed; say what it reaches now")

    def test_shrinking_keeps_the_failure_and_loses_the_rest(self):
        def check(example):
            total, choices = 0, Choices(example)
            while choices:
                total += choices.pick([0, 1, 2, 3])
                assert total < 7, total
        with self.assertRaises(Falsified) as found:
            forall(check, runs=50, seed=1)
        self.assertLessEqual(len(found.exception.example), 4)
        self.assertIn("seed 1", str(found.exception))
        forall(lambda example: None, runs=20)                # and passes when nothing fails


# ---------------------------------------------------------------------------
# 44.6.1: every incident, replayed for ever
# ---------------------------------------------------------------------------
REGRESSIONS = sorted((COMPANION / "fixtures" / "regressions").glob("*.json"))


class Regressions(unittest.TestCase):
    def test_regression(self):
        self.assertGreaterEqual(len(REGRESSIONS), 3)
        for path in REGRESSIONS:
            case = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(case=case["id"]):
                model.clear_routes()
                state, store = regress.replay(case)
                self.assertEqual(regress.verdict(case, state, store), [],
                                 case["what_went_wrong"])

    def test_a_case_fails_when_its_defect_comes_back(self):
        """A regression test that passes on the broken code is decoration.
        Put the first defect back and its case must say so."""
        from unittest import mock
        case = json.loads(REGRESSIONS[0].read_text(encoding="utf-8"))
        real = durable.step

        def step(rs, event, ctx):                # section 18.2.3, as it was
            before = rs.approval_id
            out = real(rs, event, ctx)
            if event.kind == "denied":
                rs.approval_id = before
            return out
        with mock.patch.object(durable, "step", step):
            model.clear_routes()
            state, store = regress.replay(case)
            self.assertEqual(regress.verdict(case, state, store),
                             ["invariants: finished, and waiting for something"])

    def test_a_replay_is_the_same_twice(self):
        case = json.loads(REGRESSIONS[1].read_text(encoding="utf-8"))
        ends = []
        for _ in range(2):
            model.clear_routes()
            state, store = regress.replay(case)
            ends.append((state.status, state.step, state.seq, state.answer))
        self.assertEqual(ends[0], ends[1])


# ---------------------------------------------------------------------------
# 44.7: a far side that is not too well-behaved
# ---------------------------------------------------------------------------
class FarSide(unittest.TestCase):
    def test_the_same_seed_fails_in_the_same_places(self):
        def failures(seed):
            far, out = Unreliable(seed, error_rate=0.2, sleep=lambda s: None), []
            for i in range(200):
                try:
                    far.before("tool")
                except Transient:
                    out.append(i)
            return out
        self.assertEqual(failures(7), failures(7))
        self.assertNotEqual(failures(7), failures(8))

    def test_it_fails_at_the_stated_rate_and_has_a_tail(self):
        slept = []
        far = Unreliable(3, sleep=slept.append)
        for _ in range(20_000):
            try:
                far.before("tool")
            except Transient:
                pass
        self.assertAlmostEqual(far.failures / far.calls, 0.019, delta=0.004)
        slept.sort()
        p50, p99 = slept[len(slept) // 2], slept[int(0.99 * len(slept))]
        self.assertAlmostEqual(p50, 0.08, delta=0.01)
        self.assertGreater(p99 / p50, 8)                     # a mean would have hidden this

    def test_over_a_far_side_that_fails_one_call_in_five_every_effect_happens_once(self):
        """The error paths are not dead code in this suite: forty refund
        runs, each over its own unreliable far side, and each refund,
        email and note lands exactly once."""
        for seed in range(40):
            with self.subTest(seed=seed):
                model.clear_routes()
                clock = regress._Clock()
                real, durable.CLOCK = durable.CLOCK, clock
                try:
                    store, world = SqliteStateStore(), World()
                    plane = unreliable(make_tools(world),
                                       Unreliable(seed, error_rate=0.2, sleep=lambda s: None))
                    fakes.use(fakes.PolicyTransport(from_transcript(refund_agent)), prefix="far")
                    rel = Reliability(health=HealthView(threshold=10_000), sleep=clock.advance,
                                      rng=random.Random(seed))
                    deps = reliable(durable.Deps(
                        store=store, tools=plane, gateway=Gateway("far"),
                        policy=SimplePolicy(plane, on_decision=store.fire)), rel)
                    store.create(RunState.new("r", goal=GOAL, principal="support"))
                    for _ in range(40):
                        worker_loop(WorkerConfig("w", lease_s=600.0), WorkerDeps(
                            store=store, agent=deps, scheduler=Scheduler(store, SchedConfig(50)),
                            tenants=Tenants(store, pool_size=2), shutdown=regress._UntilIdle()))
                        clock.advance(10)
                    self.assertEqual(load(store, "r").status, RunStatus.COMPLETED)
                    self.assertEqual((len(world.refunds), len(world.emails), len(world.notes)),
                                     (1, 1, 1))
                finally:
                    durable.CLOCK = real


# ---------------------------------------------------------------------------
# 44.8: a baseline for what a run costs
# ---------------------------------------------------------------------------
class Cost(unittest.TestCase):
    def tokens(self, system_suffix: str = "") -> dict:
        model.clear_routes()
        store, world = SqliteStateStore(), World()
        plane = make_tools(world)
        fakes.use(fakes.PolicyTransport(from_transcript(refund_agent)), prefix="cost")
        deps = durable.Deps(store=store, tools=plane, gateway=Gateway("cost"),
                            policy=SimplePolicy(plane, on_decision=store.fire))
        run = RunState.new("r", goal=GOAL + system_suffix, principal="support")
        store.create(run)
        state = durable.work(deps, "w", "r")
        return {"steps": state.step, "input_tokens": state.budget_spent.input_tokens,
                "output_tokens": state.budget_spent.output_tokens}

    def test_tokens_have_not_grown(self):
        golden = GOLDEN / "refund_tokens.json"
        now = self.tokens()
        if UPDATE or not golden.exists():
            golden.write_text(json.dumps(now, indent=1) + "\n", encoding="utf-8")
        was = json.loads(golden.read_text(encoding="utf-8"))
        self.assertEqual(now["steps"], was["steps"])
        self.assertLessEqual(now["input_tokens"], was["input_tokens"] * 1.10,
                             "this run reads more than 10% more than it did. Nothing fails "
                             "when that happens, and the bill goes up. If it is meant, run "
                             "the tests with UPDATE_GOLDEN=1.")

    def test_a_paragraph_added_to_every_step_trips_it(self):
        was = json.loads((GOLDEN / "refund_tokens.json").read_text(encoding="utf-8")) \
            if (GOLDEN / "refund_tokens.json").exists() else self.tokens()
        padded = self.tokens(" Always double-check the order before acting, and explain "
                             "your reasoning at length, citing the policy that applies." * 2)
        self.assertEqual(padded["steps"], was["steps"])       # the answers are just as good
        self.assertGreater(padded["input_tokens"], was["input_tokens"] * 1.10)


if __name__ == "__main__":
    unittest.main()
