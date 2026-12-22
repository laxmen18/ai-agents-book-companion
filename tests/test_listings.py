"""The printed code and this repository must not drift apart.

For each listing below, every top-level function and class the book prints
must appear in the named module with an identical AST (comments and
formatting are free to differ; code is not). A method or a class constant
printed on its own must be in some class of the module in that form. When this test fails, either the
book or the repository is wrong, and the fix is to change one to match the
other on purpose.
"""
import ast
import pathlib
import re
import sys
import textwrap
import unittest

from tests._path import BOOK, COMPANION

# (chapter or appendix, first line of the listing, module in ref/)
LISTINGS = [
    ("09", '"""model.py: one interface over several providers.', "model.py"),
    ("09", "Transport = Callable[[dict], dict]       # provider request in, response out", "model.py"),
    ("11", '"""tools.py: the registry and the dispatcher."""', "tools.py"),
    ("11", '"""agent.py: the reference implementation, version 1 (naive).', "agent_v1.py"),
    ("11", '"""trace.py: the smallest useful trace."""', "trace.py"),
    ("11", "@dataclass\nclass Budget:", "agent.py"),
    ("11", "def call_fingerprint(call) -> str:", "agent.py"),
    ("11", "def tool_error(what: str, *, because: str, now_what: str) -> str:", "agent.py"),
    ("18", '"""machine.py: the agent as an explicit state machine.', "machine.py"),
    ("18", "def step(rs: RunState, event: \"Event\", ctx) -> RunState:", "machine.py"),
    ("18", "def drive(rs: RunState, ctx) -> RunState:", "machine.py"),
    ("18", "def rebuild(run_id: str, events: list[Event], ctx) -> RunState:", "machine.py"),
    ("19", '"""harness.py: the minimum honest evaluation. About 120 lines.', "harness.py"),
    ("19", "def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:", "harness.py"),
    ("15", '"""plan.py: the plan representation used for the rest of the book."""', "plan.py"),
    ("15", '"""executor.py: sequential, single-process. About 45 lines.', "executor.py"),
    ("15", "def should_replan(step, observation, spend) -> str | None:", "executor.py"),
    ("30", "from dataclasses import dataclass, field\n\n@dataclass(frozen=True)\nclass ContextBudget:", "context.py"),
    ("30", "def assert_fits(context: AssembledContext, budget: ContextBudget) -> None:", "context.py"),
    ("30", "def select_greedy(pool: list[Candidate], budget: int, score) -> list[Candidate]:", "context.py"),
    ("30", "@dataclass(frozen=True)\nclass ToolCompressor:", "context.py"),
    ("30", "class PrefixWatcher:", "context.py"),
    ("30", "def budget_for(step: int, window: int, reserve: int) -> ContextBudget:", "context.py"),
    ("30", "class Segment(Protocol):", "context.py"),
    ("30", "class ContextAssembler:", "context.py"),
    ("20", "def idempotency_key(run_id: str, call: ToolCall) -> str:", "durable.py"),
    ("23", "@dataclass(frozen=True)\nclass Capability:", "durable.py"),
    ("38", "class RunStatus(str, Enum):", "durable.py"),
    ("38", "@dataclass\nclass Lease:", "durable.py", {"Lease"}),   # reap(): a later stage
    ("39", "@dataclass\nclass RunState:", "durable.py"),
    ("39", "@dataclass\nclass EffectRecord:", "durable.py"),
    ("39", "def effectful_step(ctx: RunContext, call: ToolCall, store) -> str:", "durable.py"),
    ("39", "def load(store, run_id: str) -> RunState:", "durable.py"),
    ("39", "def resume(store, run_id: str, worker_id: str, deps: Deps) -> RunContext:", "durable.py"),
    ("39", "def rebuild_messages(events: Iterable[Event], state: RunState) -> list[Message]:", "durable.py"),
    ("39", "def reconcile_effects(ctx: RunContext, store) -> None:", "durable.py"),
    ("39", "def reconcile_world(ctx: RunContext, deps: Deps) -> None:", "durable.py"),
    ("39", "MIGRATIONS: dict[int, Callable[[dict], dict]] = {}", "durable.py"),
    ("39", "def step_and_emit(rs: RunState, event: Event,", "durable.py"),
    ("39", "class DurableKernel:", "durable.py"),
    ("39", "KILL_POINTS = [", "durable.py", {"KILL_POINTS"}),
    ("39", "KILL_POINTS = [", "crashtest.py", {"test_resumption_at_every_boundary"}),
    ("39", "@contextmanager\ndef kill_at(point: str, step: int):", "durable.py"),
    ("39", "def still_wanted(ctx: RunContext, deps) -> bool:", "durable.py"),
    ("32", '"""taskgraph.py: the plan representation used from here to Chapter 40."""', "taskgraph.py"),
    ("32", "class TaskGraph:", "taskgraph.py"),
    ("32", "def should_decompose(node: Node, planner, depth: int, cfg) -> bool:", "taskgraph.py"),
    ("32", "def verify_plan(g: TaskGraph, registry, budget) -> list[Problem]:", "taskgraph.py"),
    ("32", "def _repair(self, g: TaskGraph, problems: list[Problem], budget) -> TaskGraph:", "taskgraph.py"),
    ("32", "def over_decomposed(g: TaskGraph) -> bool:", "taskgraph.py"),
    ("32", "def phantoms(g: TaskGraph) -> list[str]:", "taskgraph.py"),
    ("32", "def _is_restatement(subtasks: list[str], node: Node) -> bool:", "taskgraph.py"),
    ("32", "class HierarchicalPlanner:", "taskgraph.py"),
    ("32", 'DECOMPOSE_PROMPT = """Break this goal into subtasks.', "taskgraph.py"),
    ("40", "def execute_dag(g: TaskGraph, run_id: str, deps, max_parallel: int = 4)", "graph.py"),
    ("40", "@dataclass\nclass GraphState:\n    run_id: str", "graph.py"),
    ("40", "@dataclass\nclass GraphState:\n    ...", "graph.py"),
    ("40", "def run_node(node: Node, gs: GraphState, deps) -> Outcome:", "graph.py"),
    ("40", "@dataclass(frozen=True)\nclass Loop:", "graph.py"),
    ("40", "@dataclass\nclass LoopGuard:", "graph.py"),
    ("40", "@dataclass(frozen=True)\nclass Progress:", "graph.py"),
    ("40", "def turn_loop(g: TaskGraph, gs: GraphState, loop_id: str, deps) -> str:", "graph.py"),
    ("40", "@dataclass(frozen=True)\nclass GraphMutation:", "graph.py"),
    ("40", "def apply_mutation(gs: GraphState, g: TaskGraph, m: GraphMutation) -> None:", "graph.py"),
    ("40", "@dataclass\nclass Claim:", "scheduler.py"),
    ("40", "def child_run_id(node: Node, gs: GraphState) -> str:", "graph.py"),
    ("40", "def spawn_child(node: Node, gs: GraphState, deps) -> None:", "graph.py"),
    ("40", "def outcome_from_child(node: Node, child, gs: GraphState, deps) -> Outcome:", "graph.py"),
    ("40", "for tick in range(max_ticks):", "graphrun.py", "graph_work"),
    ("40", "def reconcile_graph(gs: GraphState, g: TaskGraph, deps) -> None:", "graph.py"),
    ("40", "def content_key(node: Node, gs: GraphState, deps) -> str:", "graph.py"),
    ("40", "def restart(prev: TaskGraph, changes: dict[str, dict]) -> TaskGraph:", "graph.py"),
    ("40", "def reusable(node: Node, key: str, deps) -> Outcome | None:", "graph.py"),
    ("40", "class GraphExecutor:\n    def __init__", "graph.py"),
    ("40", "class GraphExecutor:\n    ...", "graph.py"),
    ("40", "class WorkerPool:", "graph.py"),
    ("42", "class Heartbeat:", "queues.py"),
    ("42", "def stuck(store, for_s: float) -> list[str]:", "queues.py"),
    ("42", "def concurrency_cap(tenant: Tenant, pool_size: int, active_tenants: int) -> int:", "queues.py"),
    ("42", "@dataclass\nclass DeadLetter:", "queues.py"),
    ("42", "DEGRADATION_LADDER = [", "queues.py"),
    ("42", "class TokenBucket:", "queues.py"),
    ("42", "def on_rate_limited(retry_after: float | None, bucket: TokenBucket) -> float:", "queues.py"),
    ("42", "def worker_loop(cfg: WorkerConfig, deps: WorkerDeps) -> None:", "queues.py"),
    ("42", "def run_claimed(run_id: str, cfg: WorkerConfig, deps: WorkerDeps) -> None:", "queues.py"),
    ("42", "def admit(req: RunRequest, health: SystemHealth, deps) -> Admission:", "queues.py"),
    ("24", "def with_retry(fn, *, attempts: int = 3, base: float = 0.25,", "reliability.py"),
    ("43", "def _attempts(self, call: ToolCall, cap, key: str | None, breaker: Breaker)", "reliability.py"),
    ("43", "class RetryBudget:", "reliability.py"),
    ("43", "async def hedged(call: ToolCall, ctx, p95_s: float) -> str:", "reliability.py"),
    ("43", "class ReliableGateway:", "reliability.py"),
    ("43", "def available_tools(reg: ToolRegistry, health: HealthView) -> list[dict]:", "reliability.py"),
    ("43", "def default_caps(timeouts: dict[str, float], cap: int = 8,", "reliability.py"),
    ("43", "@dataclass\nclass Allowance:", "reliability.py"),
    ("43", "@dataclass\nclass BudgetStack:", "reliability.py"),
    ("43", "def check_invariants(s: RunState, max_input_tokens: float | None = None)", "reliability.py"),
    ("43", "def recover(run_id: str, store) -> RunState:", "reliability.py"),
    ("43", "class Mode(enum.IntEnum):", "reliability.py"),
    ("43", "class DegradationController:", "reliability.py"),
    ("43", "def approach(call: ToolCall) -> tuple:", "reliability.py"),
    ("43", "def worth_asking(p_alone: float, value_usd: float, more_usd: float,", "reliability.py"),
    ("43", "ASK_HUMAN = Tool(", "reliability.py"),
    ("43", "def open(self, state: RunState, reason: str) -> None:", "reliability.py"),
    ("43", "def wasted_spend(runs: Iterable[tuple[RunStatus, float]]) -> float:", "reliability.py"),
    ("43", "def reliable(deps, rel: Reliability, fallback=None):", "reliability.py"),
    ("43", "def advance(self, ctx):", "reliability.py"),
    ("43", "def _put_down(self, ctx, unknown: Ambiguous):", "reliability.py"),
    ("44", "CASES = [", "../tests/test_ch44.py"),
    ("44", "def test_budget_is_never_exceeded(self):", "../tests/test_ch44.py"),
    ("44", "def test_schema_and_handler_agree(self):", "../tests/test_ch44.py"),
    ("44", "def invalid(self, call: ToolCall) -> str | None:", "durable.py"),
    ("44", "def test_tool_block_snapshot(self):", "../tests/test_ch44.py"),
    ("44", "def test_parser_never_raises(self):", "../tests/test_ch44.py"),
    ("44", "def check(self) -> None:", "../fixtures/sim.py"),
    ("44", "class Choices:", "proptest.py"),
    ("44", "def play(self) -> \"Sim\":", "../fixtures/sim.py"),
    ("44", "ALWAYS = {\"work\": 100, \"say\": 20, \"tool_fault\": 24, \"crash\": 14, \"tick\": 20,", "../fixtures/sim.py"),
    ("44", "def test_regression(self):", "../tests/test_ch44.py"),
    ("44", "class Unreliable:", "../fixtures/flaky.py"),
    ("44", "def test_tokens_have_not_grown(self):", "../tests/test_ch44.py"),
    ("appB", "@dataclass(frozen=True)\nclass ToolCall:", "model.py"),
    ("appB", "@dataclass(frozen=True)\nclass Tool:", "tools.py"),
    ("appB", "@dataclass\nclass Budget:", "agent.py"),
    ("appB", "class S(str, Enum):", "machine.py"),
    ("appB", "class ContextAssembler:", "context.py"),
    ("appB", "@dataclass\nclass RunState:", "durable.py"),
    ("appB", "class SqliteStateStore:", "store.py"),
    ("appB", "class GraphExecutor:", "graph.py"),
    ("appB", "@dataclass\nclass WorkerConfig:", "queues.py"),
    ("appB", "def reliable(deps, rel: Reliability, fallback=None): ...", "reliability.py"),
    ("appB", "def evaluate(agent_factory, tasks: list[Task], n: int = 20,", "harness.py"),
    ("appB", "def forall(check: Callable[[list[int]], None], *, runs: int = 200,", "proptest.py"),
    ("appB", "def build(world: World, store: SqliteStateStore) -> Deps:", "../scripts/appB_one_run.py"),
    # Part XIX: the platform, in agentplatform/ (Python 3.11).
    *([] if sys.version_info < (3, 11) else [
        ("96", "class ModelGateway(Protocol):", "agentplatform/interfaces.py"),
        ("97", "@dataclass(frozen=True)\nclass ModelEntry:", "agentplatform/gateway/catalogue.py"),
        ("97", "@dataclass(frozen=True)\nclass Route:", "agentplatform/gateway/routing.py"),
        ("97", "@dataclass(frozen=True)\nclass UsageRecord:", "agentplatform/gateway/usage.py"),
        ("97", "class Gateway:", "agentplatform/gateway/gateway.py"),
        ("98", "@dataclass(frozen=True)\nclass SubtaskLimits:", "agentplatform/sdk/config.py",
         {"SubtaskLimits", "AgentConfig"}),
        ("99", "@dataclass(frozen=True)\nclass ToolSpec:", "agentplatform/tools/spec.py"),
        ("99", "def select(product: str, capability: Capability, task: str,",
         "agentplatform/tools/registry.py"),
        ("99", "async def execute(self, call: ToolCall, grant: CredentialGrant,",
         "agentplatform/tools/executor.py"),
        ("99", "def mint_capability(principal: Principal, product: ProductScope,",
         "agentplatform/tools/permissions.py"),
        ("99", "class Registry:", "agentplatform/tools/registry.py"),
        ("100", "async def propose_memory(self, cand: MemoryCandidate, ctx: CallContext)",
         "agentplatform/memory/memory.py"),
        ("100", "async def retrieve(self, principal: str, corpus: str, query: str,",
         "agentplatform/memory/retrieval.py"),
        ("100", "async def assemble(ctx: RunContext, memory: MemoryPlane, tools: ToolPlane)",
         "agentplatform/memory/assembler.py"),
        ("98", "@dataclass(frozen=True)\nclass SubtaskLimits:", "agentplatform/kernel/runs.py",
         {"RunState", "RunContext"}),
        ("98", "class S(str, Enum):", "agentplatform/kernel/runs.py"),
        ("98", "async def execute_tools(ctx: RunContext, calls: list[ToolCall]) -> ToolPhase:",
         "agentplatform/kernel/executor.py"),
        ("98", "def spawn_subtasks(ctx: RunContext, specs: list[SubtaskSpec]) -> list[RunSpec]:",
         "agentplatform/kernel/executor.py"),
        ("98", "class RunBudget:", "agentplatform/kernel/budget.py"),
        ("98", "class Kernel:", "agentplatform/kernel/kernel.py"),
        ("98", "async def worker_loop(cfg: WorkerConfig, kernel: Kernel, deps: Deps) -> None:",
         "agentplatform/kernel/kernel.py"),
        ("98", "def holds(before: RunState, ev: Event, rs: RunState) -> None:", "../tests/test_ch98.py"),
        ("102", "def resume_trace(ctx: RunContext, tracer) -> TraceContext:",
         "agentplatform/observe/pipeline.py"),
        ("102", "@dataclass\nclass PlatformGateSuite(GateSuite):", "agentplatform/observe/gate.py"),
        ("103", "async def create(req: CreateRequest, deps: Deps) -> Admission:",
         "agentplatform/api/service.py"),
        ("104", "def platform_canary_tick(release: str, workers: WorkerFleet, metrics: Metrics,",
         "agentplatform/deploy/canary.py"),
        ("101", "class Broker:", "agentplatform/security/broker.py"),
        ("101", "@dataclass(frozen=True)\nclass ApprovalRequest:", "agentplatform/security/approvals.py"),
    ]),
    *([] if sys.version_info < (3, 11) else [           # `except*` needs 3.11 to parse
        ("41", "def independent(a: ToolCall, b: ToolCall, tools: ToolPlane) -> bool:", "concurrency.py"),
        ("41", "def waves(calls: list[ToolCall], tools: ToolPlane)", "concurrency.py"),
        ("41", "async def run_wave(wave: list[ToolCall], ctx: StepContext", "concurrency.py"),
        ("41", "async def execute_one(call: ToolCall, ctx: StepContext", "concurrency.py"),
        ("41", "@dataclass\nclass CancelScope:", "concurrency.py"),
        ("41", "async def shielded(aw):", "concurrency.py"),
        ("41", "async def execute_effectful(call: ToolCall, ctx, scope: CancelScope)", "concurrency.py"),
        ("41", "@dataclass\nclass Branch:", "concurrency.py"),
        ("41", "def merge(branches: list[Branch], parent: Context,", "concurrency.py"),
        ("41", "def worth_speculating(p: float, saves_s: float, cost_usd: float,", "concurrency.py"),
        ("41", "def may_speculate(call: ToolCall, tools: ToolPlane) -> bool:", "concurrency.py"),
        ("41", "@dataclass\nclass StepContext:", "concurrency.py"),
        ("41", "async def execute_step(ctx: StepContext, calls: list[ToolCall],", "concurrency.py"),
        ("appB", "def waves(calls: list[ToolCall], tools: ToolPlane) -> list[list[ToolCall]]: ...",
         "concurrency.py"),
    ]),
]


def python_blocks(chapter: str):
    stem = chapter if chapter.startswith("app") else f"ch{chapter}"     # "44", or "appB"
    path = next((BOOK / "manuscript").glob(f"{stem}_*.md"))
    text = path.read_text(encoding="utf-8")
    for m in re.finditer(r"^```python\n(.*?)^```", text, re.S | re.M):
        yield m.group(1)


def find_listing(chapter: str, first: str) -> str:
    """The listing that starts with `first`. One printed as the continuation
    of a class is indented in the book; it is returned at the left margin."""
    for src in python_blocks(chapter):
        if src.startswith(first):
            return textwrap.dedent(src)
    raise LookupError(f"no listing in chapter {chapter} starting {first!r}")


def _strip_docstrings(node):
    for n in ast.walk(node):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (n.body and isinstance(n.body[0], ast.Expr)
                    and isinstance(n.body[0].value, ast.Constant)
                    and isinstance(n.body[0].value.value, str)):
                n.body = n.body[1:] or [ast.Pass()]
    return node


def _constant(node) -> str | None:
    """The name, if `node` is a module-level NAME = ... in capitals."""
    target = (node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1
              else node.target if isinstance(node, ast.AnnAssign) else None)
    return target.id if isinstance(target, ast.Name) and target.id.isupper() else None


def definitions(tree: ast.Module) -> dict[str, ast.AST]:
    """Top-level functions, classes and constants, compared without
    docstrings (docstrings are prose, and the book sometimes shortens them)."""
    tree = _strip_docstrings(tree)
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out[node.name] = node
        elif name := _constant(node):
            out[name] = node
    return out


def methods(tree: ast.Module) -> dict[str, list[ast.AST]]:
    """Every method in the module, by name. The book sometimes prints one
    method on its own, outside its class (section 32.6's _repair)."""
    out: dict[str, list[ast.AST]] = {}
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.setdefault(node.name, []).append(node)
    return out


def dump(node) -> str:
    return ast.dump(node, include_attributes=False)


def _is_function(node) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _is_stub(node) -> bool:
    """Printed as a signature: the body is `...`, `pass`, or was only a
    docstring. The book is showing an interface, so only the interface is
    compared."""
    if not _is_function(node) or len(node.body) != 1:
        return False
    only = node.body[0]
    return isinstance(only, ast.Pass) or (
        isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant)
        and only.value.value is Ellipsis)


def _signature(node) -> tuple:
    return (type(node).__name__, node.name, dump(node.args),
            dump(node.returns) if node.returns else None,
            [dump(d) for d in node.decorator_list])


def same_function(printed, repo) -> bool:
    if not _is_function(repo):
        return False
    if _is_stub(printed):
        return _signature(printed) == _signature(repo)
    return dump(printed) == dump(repo)


def same(printed, repo) -> bool:
    """Functions and constants must be identical. A class may be extended,
    never changed: every statement the book prints must be in the
    repository's class, and the class header must match (section 11.7's
    contract)."""
    if _is_function(printed):
        return same_function(printed, repo)
    if not isinstance(printed, ast.ClassDef):
        return dump(printed) == dump(repo)
    if not isinstance(repo, ast.ClassDef):
        return False
    header = lambda c: (c.name, [dump(b) for b in c.bases], [dump(d) for d in c.decorator_list])
    repo_body = {dump(x) for x in repo.body}
    repo_methods = {x.name: x for x in repo.body if _is_function(x)}
    return header(printed) == header(repo) and all(
        same_function(x, repo_methods.get(x.name)) if _is_stub(x) else dump(x) in repo_body
        for x in printed.body if not _is_ellipsis(x))


def _is_ellipsis(node) -> bool:
    """A bare `...` in a printed class: "the rest is as shown earlier"."""
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and node.value.value is Ellipsis)


def contains_fragment(function, statements) -> bool:
    """Do `statements` appear, in order and adjacent, in some block of
    `function`? For a listing that prints part of a function's body."""
    want = [dump(s) for s in statements]
    for node in ast.walk(function):
        for block in ("body", "orelse", "finalbody"):
            stmts = getattr(node, block, [])
            if not isinstance(stmts, list):             # a lambda's body is an expression
                continue
            have = [dump(s) for s in stmts if isinstance(s, ast.stmt)]
            if any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1)):
                return True
    return False


class PrintedCodeMatchesRepository(unittest.TestCase):
    def test_every_printed_definition_is_in_the_repository(self):
        for chapter, first, module, *only in LISTINGS:
            with self.subTest(chapter=chapter, listing=first[:40]):
                source = find_listing(chapter, first)
                repo_tree = _strip_docstrings(ast.parse(
                    (COMPANION / module if module.startswith("agentplatform/") else COMPANION / "ref" / module
                     ).read_text(encoding="utf-8")))
                if only and isinstance(only[0], str):       # part of that function's body
                    self.assertTrue(
                        contains_fragment(definitions(repo_tree)[only[0]],
                                          ast.parse(source).body),
                        f"ch{chapter}'s excerpt is not in {module}:{only[0]}()")
                    continue
                printed = definitions(ast.parse(source))
                if only:
                    printed = {k: v for k, v in printed.items() if k in only[0]}
                self.assertTrue(printed, "listing defines nothing")
                repo, repo_methods = definitions(repo_tree), methods(repo_tree)
                for name, node in printed.items():
                    if (_is_function(node) and node.args.args
                            and node.args.args[0].arg == "self" and name not in repo):
                        self.assertTrue(any(same_function(node, m)
                                            for m in repo_methods.get(name, [])),
                                        f"{name}: printed in ch{chapter} as a method, and no "
                                        f"class in ref/{module} has it in that form")
                        continue
                    if not _is_function(node) and not isinstance(node, ast.ClassDef) \
                            and name not in repo:
                        attributes = {dump(x) for c in ast.walk(repo_tree)
                                      if isinstance(c, ast.ClassDef) for x in c.body}
                        self.assertIn(dump(node), attributes,
                                      f"{name}: printed in ch{chapter} as a constant, and no "
                                      f"class in ref/{module} has it in that form")
                        continue
                    self.assertIn(name, repo, f"{name} printed in ch{chapter}, missing from {module}")
                    self.assertTrue(same(node, repo[name]),
                                    f"{name}: ch{chapter} and ref/{module} differ")


if __name__ == "__main__":
    unittest.main()
