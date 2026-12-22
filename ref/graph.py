"""graph.py: executing Chapter 32's task graph. Chapter 40.

The book prints GraphState, run_node, execute_dag, the loop types
(LoopGuard, Progress, Loop), apply_mutation, reconcile_graph, content_key,
restart, GraphExecutor and WorkerPool. This file is those, plus what they
call: the artifact store, the expression evaluator behind `done_when`, and
the small pieces of bookkeeping the listings name.

Nothing here touches a database. graphrun.py is the driver that makes a
graph run durable by calling GraphExecutor.advance() once per transition
and committing what it returns before anything is started.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable, Literal

from agent import call_fingerprint
from durable import (ArtifactRef, Capability, Effect, EffectRecord, MemoryBlobs,
                     idempotency_key, now)
from model import ToolCall
from taskgraph import Criterion, Node, TaskGraph, _node_json, _order_edges

SUBAGENT = "subagent"          # a leaf whose `tool` is this is a whole run (40.5)


# ---------------------------------------------------------------------------
# Outcomes and artifacts
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Outcome:
    """What running a node once produced. Small: artifacts are references."""
    node_id: str
    status: Literal["done", "failed", "reused"]
    artifacts: dict[str, ArtifactRef] = field(default_factory=dict)
    error: str = ""
    cost_usd: float = 0.0
    mutation: "GraphMutation | None" = None     # section 40.3

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    @classmethod
    def done(cls, node_id: str, artifacts: dict[str, ArtifactRef] | None = None,
             **kw) -> "Outcome":
        return cls(node_id, "done", dict(artifacts or {}), **kw)

    @classmethod
    def fail(cls, node_id: str, error: str, **kw) -> "Outcome":
        return cls(node_id, "failed", error=str(error), **kw)

    @classmethod
    def reused(cls, node_id: str, artifacts: dict[str, ArtifactRef], **kw) -> "Outcome":
        return cls(node_id, "reused", dict(artifacts), **kw)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


class ArtifactStore:
    """Values by content. A GraphState holds the references; this holds
    the bytes. Two nodes that produce the same value store it once."""

    def __init__(self, blobs=None):
        self.blobs = blobs if blobs is not None else MemoryBlobs()

    def put(self, run_id: str, name: str, value: Any) -> ArtifactRef:
        text = canonical_json(value)
        sha = self.blobs.put(text)
        return ArtifactRef(name=name, uri=f"blob:{sha}", sha256=sha, bytes=len(text))

    def fetch(self, ref: ArtifactRef) -> Any:
        text = self.blobs.get(ref.sha256)
        if text is None:
            raise KeyError(f"artifact {ref.name!r} ({ref.sha256[:12]}) is not in the store")
        return json.loads(text)


# ---------------------------------------------------------------------------
# Section 40.1: state, and running one node
# ---------------------------------------------------------------------------

@dataclass
class LoopState:
    iterations: int = 0
    cost_usd: float = 0.0
    iterations_without_progress: int = 0
    best: float | None = None


@dataclass
class GraphState:
    run_id: str
    done: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    skipped: set[str] = field(default_factory=set)
    in_flight: set[str] = field(default_factory=set)
    attempts: dict[str, int] = field(default_factory=dict)   # failures in a row
    artifacts: dict[str, ArtifactRef] = field(default_factory=dict)
    loop_state: dict[str, LoopState] = field(default_factory=dict)
    children: dict[str, str] = field(default_factory=dict)   # node -> child run
    needs_human: dict[str, str] = field(default_factory=dict)  # node -> why
    errors: dict[str, str] = field(default_factory=dict)     # node -> last failure
    keys: dict[str, str] = field(default_factory=dict)       # node -> content key
    rounds: dict[str, int] = field(default_factory=dict)     # node -> times completed
    cost: dict[str, float] = field(default_factory=dict)     # node -> dollars so far
    approved: set[str] = field(default_factory=set)          # a person said: run it
    stopped: str = ""                                        # why the run cannot go on

    def finished(self, g) -> bool:
        settled = self.done | self.failed | self.skipped
        return not self.in_flight and all(
            g.finished(nid, settled) for nid in g.nodes)

    def blocked_reason(self, g) -> str:
        """Why nothing is ready. Four causes, and they need different fixes."""
        waiting = [n for n in g.nodes.values()
                   if n.id not in self.done | self.failed | self.skipped]
        behind = set().union(*(dependents(g, f) for f in self.failed))
        on_human = [n.id for n in waiting if n.id in self.needs_human]
        on_failed = [n.id for n in waiting if n.id in behind]
        unplanned = [n.id for n in waiting
                     if n.kind == "compound" and not g.children(n.id)]
        on_missing = [n.id for n in waiting
                      if any(a not in self.artifacts for a in n.consumes)]
        if on_human:
            return f"waiting for a person: {sorted(on_human)[:5]}"
        if on_failed:
            return f"blocked on failed nodes: {sorted(on_failed)[:5]}"
        if unplanned:
            return f"compound nodes nobody decomposed: {sorted(unplanned)[:5]}"
        if on_missing:
            return f"blocked on missing artifacts for: {sorted(on_missing)[:5]}"
        return f"cycle with no ready entry point among {sorted(n.id for n in waiting)[:5]}"

    def apply(self, node_id: str, outcome: Outcome) -> None:
        """One attempt at a node is over. The only place these sets change
        in the ordinary course of a run."""
        self.in_flight.discard(node_id)
        self.children.pop(node_id, None)
        self.cost[node_id] = self.cost.get(node_id, 0.0) + outcome.cost_usd
        if outcome.failed:
            self.attempts[node_id] = self.attempts.get(node_id, 0) + 1
            self.failed.add(node_id)
            self.errors[node_id] = outcome.error
            return
        self.attempts.pop(node_id, None)
        self.failed.discard(node_id)
        self.errors.pop(node_id, None)
        self.artifacts.update(outcome.artifacts)
        self.rounds[node_id] = self.rounds.get(node_id, 0) + 1
        self.done.add(node_id)

    def reset_to_ready(self, node_id: str) -> None:
        """Retry in place: same id, so nothing that refers to it changes."""
        self.in_flight.discard(node_id)
        self.failed.discard(node_id)
        self.done.discard(node_id)

    def skip_dependents(self, g, node_id: str) -> list[str]:
        """Everything that can no longer run because `node_id` failed for
        good. Skipped, not failed: the failure is one node's."""
        dead = sorted(dependents(g, node_id) - self.done - self.failed - self.in_flight)
        self.skipped.update(dead)
        return dead

    def mark_needs_human(self, node_id: str, why: str) -> None:
        """Out of flight, and not offered again until a person says what
        it did."""
        self.in_flight.discard(node_id)
        self.needs_human[node_id] = why

    @property
    def spent_usd(self) -> float:
        return sum(self.cost.values())

    # --- not printed ---------------------------------------------------------
    def settle_by_hand(self, node_id: str, outcome: Outcome | None) -> None:
        """A person decided. An outcome: that is what happened. None: it did
        not happen, or it should happen again; run it."""
        self.needs_human.pop(node_id, None)
        if outcome is None:
            self.approved.add(node_id)
        else:
            self.apply(node_id, outcome)


class Deadlocked(Exception):
    pass


def dependents(g: TaskGraph, node_id: str) -> set[str]:
    """Every node that cannot start until `node_id` has finished: through
    depends_on, through an artifact, or by sitting under a node that waits."""
    edges, _ = _order_edges(g)
    seen, frontier = set(), [(node_id, "e")]
    while frontier:
        for w in edges[frontier.pop()]:
            if w not in seen:
                seen.add(w)
                frontier.append(w)
    line = {a.id for a in g.ancestors(node_id)} | {node_id}
    return {i for i, point in seen if point == "s"} - line


def run_node(node: Node, gs: GraphState, deps) -> Outcome:
    inputs = {name: deps.artifacts.fetch(gs.artifacts[name])
              for name in node.consumes}
    inputs |= feedback(node, gs, deps)       # ${name?}: the last pass's value (40.2)
    call = node_call(node, gs, bind(node.args, inputs))
    key = None
    if deps.tools.effect_class(node.tool) != Effect.READ:
        key = idempotency_key(gs.run_id, call)       # section 20.3: same on a retry
    observation = deps.tools.execute(call, deps.capability, idempotency_key=key)
    if observation.startswith("ERROR"):
        return Outcome.fail(node.id, observation)
    result = parse_result(observation)

    produced, values = {}, {}
    for spec in node.produces:
        value = extract(result, spec.name)
        if spec.schema and not validates(value, spec.schema):
            # A node that declared an artifact and produced something else
            # is a failure, not a success with a surprise. Downstream nodes
            # declared a dependency on the DECLARED shape.
            return Outcome.fail(node.id,
                                f"artifact {spec.name} does not match its schema")
        values[spec.name] = value
        produced[spec.name] = deps.artifacts.put(gs.run_id, spec.name, value)

    ok, why = satisfies(node.done_when, {**inputs, **_fields(result), **values}, deps)
    if not ok:                                               # section 32.3
        return Outcome.fail(node.id, f"completion criterion not met: {why}")
    return Outcome.done(node.id, artifacts=produced,
                        cost_usd=cost_of(result, node.est_cost_usd),
                        mutation=deps.expand(node, values) if deps.expand else None)


# --- what run_node calls (not printed) ------------------------------------------

_REF = re.compile(r"\$\{([A-Za-z_][\w.]*)\??\}")
_OPTIONAL = re.compile(r"\$\{([A-Za-z_]\w*)[\w.]*\?\}")


def feedback(node: Node, gs: GraphState, deps) -> dict[str, Any]:
    """Optional inputs. `${test_result?}` in a node's arguments is the value
    of that artifact if it exists and None if it does not, and it is not a
    dependency: this is how the first node of a loop body reads what the
    last pass produced without waiting for it on the first pass."""
    names = set(_OPTIONAL.findall(canonical_json(node.args)))
    return {n: deps.artifacts.fetch(gs.artifacts[n]) if n in gs.artifacts else None
            for n in names - set(node.consumes)}


def bind(args: Any, inputs: dict[str, Any]) -> Any:
    """Substitute ${artifact} and ${artifact.field} in a node's arguments.
    A value that is exactly one reference keeps its type (section 15.3.1)."""
    if isinstance(args, dict):
        return {k: bind(v, inputs) for k, v in args.items()}
    if isinstance(args, list):
        return [bind(v, inputs) for v in args]
    if not isinstance(args, str):
        return args
    whole = _REF.fullmatch(args)
    if whole:
        return _path(inputs, whole.group(1))
    return _REF.sub(lambda m: str(_path(inputs, m.group(1))), args)


def _path(values: dict[str, Any], dotted: str) -> Any:
    name, *rest = dotted.split(".")
    if name not in values:
        raise KeyError(f"argument refers to {name!r}, which the node does not consume")
    cur = values[name]
    for part in rest:
        if cur is None:                 # an optional input that is not there yet
            return None
        cur = cur[part] if isinstance(cur, dict) else cur[int(part)]
    return cur


def parse_result(observation: str) -> Any:
    try:
        return json.loads(observation)
    except (ValueError, TypeError):
        return observation


def _fields(result: Any) -> dict[str, Any]:
    return result if isinstance(result, dict) else {}


def cost_of(result: Any, estimate: float = 0.0) -> float:
    """A tool plane that meters says so in its result. One that does not
    is charged at the plan's estimate, so that a budget still binds."""
    cost = _fields(result).get("cost_usd")
    return float(cost) if isinstance(cost, (int, float)) else estimate


def extract(result: Any, name: str) -> Any:
    """The value of the artifact called `name` in a tool's result: the field
    of that name if the result is an object that has one, else all of it."""
    if isinstance(result, dict) and name in result:
        return result[name]
    return result


_SCHEMA_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
                 "array": list, "object": dict, "null": type(None)}


def validates(value: Any, schema: dict) -> bool:
    """JSON Schema, the subset artifacts use: type, enum, pattern, minimum,
    maximum, required, properties, items."""
    want = schema.get("type")
    if want:
        py = _SCHEMA_TYPES.get(want)
        if py is None or not isinstance(value, py):
            return False
        if isinstance(value, bool) and want in ("integer", "number"):
            return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if "pattern" in schema and not (isinstance(value, str)
                                    and re.search(schema["pattern"], value)):
        return False
    if "minimum" in schema and not value >= schema["minimum"]:
        return False
    if "maximum" in schema and not value <= schema["maximum"]:
        return False
    if isinstance(value, dict):
        if any(k not in value for k in schema.get("required", [])):
            return False
        for k, sub in schema.get("properties", {}).items():
            if k in value and not validates(value[k], sub):
                return False
    if isinstance(value, list) and "items" in schema:
        return all(validates(v, schema["items"]) for v in value)
    return True


def satisfies(criterion: Criterion, names: dict[str, Any], deps) -> tuple[bool, str]:
    """Is the node done? Evaluated HERE, by the executor, never by the tool
    that did the work (section 32.1's verified boundary).

      artifact_valid   every declared artifact was produced and validated,
                       which run_node has already checked
      assertion        an expression over artifacts and result fields
      tool_check       the same, and it may call read-only tools
      model_says       accepted as given: the weakest criterion, and the
                       reason section 32.7 calls such a leaf a phantom
    """
    if criterion.kind in ("artifact_valid", "model_says") or not criterion.expr:
        return True, ""
    tools = deps.tools if criterion.kind == "tool_check" else None
    try:
        value = evaluate(criterion.expr, names, tools, getattr(deps, "capability", None))
    except CheckError as exc:
        return False, f"{criterion.expr!r}: {exc}"
    return bool(value), "" if value else f"{criterion.expr!r} is false"


class CheckError(Exception):
    pass


_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
        ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b}
_CMP = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b,
        ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
        ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
        ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_FUNCS = {"len": len, "sum": sum, "min": min, "max": max, "all": all, "any": any,
          "abs": abs}


def evaluate(expr: str, names: dict[str, Any], tools=None, capability=None) -> Any:
    """A completion criterion is data a model wrote, so it is never passed
    to eval(). This walks the syntax tree and allows: names (artifacts and
    result fields), literals, comparison, arithmetic, and/or/not, `.field`
    and `[i]` on values, seven pure functions, and, for a tool_check only,
    calls to tools declared read-only. Anything else is an error, and an
    error is a criterion that was not met."""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise CheckError(f"not an expression ({exc.msg})") from None

    def ev(n):
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, ast.Name):
            if n.id in ("true", "false", "null"):
                return {"true": True, "false": False, "null": None}[n.id]
            if n.id not in names:
                raise CheckError(f"no artifact or result field named {n.id!r}")
            return names[n.id]
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(e) for e in n.elts]
        if isinstance(n, ast.Attribute):
            base = ev(n.value)
            if isinstance(base, dict) and n.attr in base:
                return base[n.attr]
            raise CheckError(f"no field {n.attr!r}")
        if isinstance(n, ast.Subscript):
            try:
                return ev(n.value)[ev(n.slice)]
            except (KeyError, IndexError, TypeError):
                raise CheckError("bad subscript") from None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return not ev(n.operand)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.BoolOp):
            vals = (ev(v) for v in n.values)
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, right in zip(n.ops, n.comparators):
                right = ev(right)
                if type(op) not in _CMP or not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            args = [ev(a) for a in n.args]
            if n.func.id in _FUNCS and not n.keywords:
                return _FUNCS[n.func.id](*args)
            return call_check(n.func.id, args, {k.arg: ev(k.value) for k in n.keywords})
        raise CheckError(f"{type(n).__name__} is not allowed in a criterion")

    def call_check(name, args, kwargs):
        if tools is None:
            raise CheckError(f"{name}() is a call; only a tool_check may call tools")
        if name not in tools.registry:
            raise CheckError(f"no tool named {name!r}")
        if tools.effect_class(name) != Effect.READ:
            raise CheckError(f"{name} is not read-only; a check may not have effects")
        params = list(tools.registry[name].schema.get("properties", {}))
        if len(args) > len(params):
            raise CheckError(f"{name}() takes {len(params)} arguments")
        out = tools.execute(ToolCall(f"check:{name}", name,
                                     {**dict(zip(params, args)), **kwargs}), capability)
        if out.startswith("ERROR"):
            raise CheckError(out.splitlines()[0])
        return parse_result(out)

    try:
        return ev(tree.body)
    except CheckError:
        raise
    except Exception as exc:             # a type error in a model-written expression
        raise CheckError(f"{type(exc).__name__}: {exc}") from None


# ---------------------------------------------------------------------------
# The pool, and the algorithm of section 40.1
# ---------------------------------------------------------------------------

class WorkerPool:
    """Bounded, non-blocking harvest. `drain` never waits, because the
    caller is a tick (section 40.7) and not a loop."""
    def __init__(self, size: int):
        self.size = size
        self._exec = ThreadPoolExecutor(max_workers=size)
        self._live: dict[str, Future] = {}

    def free_slots(self) -> int:
        return self.size - len(self._live)

    def submit(self, node, fn) -> None:
        self._live[node.id] = self._exec.submit(fn)

    def drain(self) -> list[tuple[str, Outcome]]:
        done = [(nid, f) for nid, f in self._live.items() if f.done()]
        for nid, _ in done:
            del self._live[nid]
        return [(nid, _outcome_of(nid, f)) for nid, f in done]

    def wait(self, timeout: float | None = None) -> None:
        """For a caller that IS a loop: block until something has finished.
        It harvests nothing; drain() does that."""
        if self._live:
            wait_for(list(self._live.values()), timeout, return_when=FIRST_COMPLETED)

    def cancel(self, node_ids: set[str]) -> None:
        for nid in node_ids & self._live.keys():
            self._live[nid].cancel()        # section 41.4: this is a REQUEST

    # --- not printed ---------------------------------------------------------
    def close(self, wait: bool = True) -> None:
        """With wait, everything submitted runs to the end: what a dead
        worker had sent still lands on the far side."""
        self._exec.shutdown(wait=wait, cancel_futures=not wait)

    def __enter__(self) -> "WorkerPool":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _outcome_of(node_id: str, f: Future) -> Outcome:
    """A node function returns an Outcome. If it raised instead, that is a
    failed node, not a failed executor."""
    if f.cancelled():
        return Outcome.fail(node_id, "cancelled before it started")
    exc = f.exception()
    if exc is not None:
        return Outcome.fail(node_id, f"{type(exc).__name__}: {exc}")
    return f.result()


def execute_dag(g: TaskGraph, run_id: str, deps, max_parallel: int = 4) -> GraphState:
    gs = GraphState(run_id)
    with WorkerPool(max_parallel) as pool:
        while not gs.finished(g):
            ready = [n for n in g.ready(gs.done)          # section 32.3
                     if n.id not in gs.in_flight | gs.failed]
            if not ready and not gs.in_flight:
                raise Deadlocked(gs.blocked_reason(g))    # section 40.1
            for node in ready[:pool.free_slots()]:
                gs.in_flight.add(node.id)
                pool.submit(node, partial(run_node, node, gs, deps))
            pool.wait()
            for node_id, outcome in pool.drain():
                gs.apply(node_id, outcome)
    return gs


# ---------------------------------------------------------------------------
# Section 40.2: loops
# ---------------------------------------------------------------------------

@dataclass
class LoopGuard:
    max_iterations: int = 5
    max_total_cost_usd: float = 2.0
    require_progress_every: int = 2     # iterations without progress before stopping

    def check(self, node_id: str, gs: GraphState) -> str | None:
        st = gs.loop_state[node_id]
        if st.iterations >= self.max_iterations:
            return f"{node_id}: iteration cap ({self.max_iterations})"
        if st.cost_usd >= self.max_total_cost_usd:
            return f"{node_id}: cost cap (${self.max_total_cost_usd})"
        if st.iterations_without_progress >= self.require_progress_every:
            return f"{node_id}: no progress in {self.require_progress_every} iterations"
        return None


@dataclass(frozen=True)
class Progress:
    """A value that must strictly improve, or the cycle stops."""
    name: str
    expr: str                           # over artifacts, like a criterion's
    direction: Literal["decrease", "increase"]

    def measure(self, artifacts: dict[str, Any]) -> float:
        return float(evaluate(self.expr, artifacts))

    def improved(self, before: float, after: float) -> bool:
        return after < before if self.direction == "decrease" else after > before


REPAIR_PROGRESS = Progress(
    name="failing_tests",
    expr="test_result.failing",
    direction="decrease")


@dataclass(frozen=True)
class Loop:
    """Declared on a compound node. Its subtree is the body; going round
    again means its leaves become ready again."""
    until: Criterion                    # checked by the executor after each pass
    progress: Progress
    terminates_because: str             # one sentence; validate_loops insists
    guard: LoopGuard = field(default_factory=LoopGuard)

    # --- not printed ---------------------------------------------------------
    @classmethod
    def from_json(cls, doc: dict) -> "Loop":
        return cls(until=Criterion(**doc["until"]), progress=Progress(**doc["progress"]),
                   terminates_because=doc["terminates_because"],
                   guard=LoopGuard(**doc.get("guard", {})))


def graph_from_json(doc) -> TaskGraph:
    return TaskGraph.from_json(doc, loop=Loop.from_json)


def validate_loops(g: TaskGraph) -> list[str]:
    """The structural rule of section 40.2, checked: a loop sits on a
    compound node, no loop is nested in another's body without being a
    compound of its own, and each one says why it ends."""
    problems = []
    for nid, loop in g.loops.items():
        if nid not in g.nodes:
            problems.append(f"{nid}: loop declared on a node that does not exist")
        elif g.nodes[nid].kind != "compound" or not g.children(nid):
            problems.append(f"{nid}: a loop needs a compound node with a body")
        if len(loop.terminates_because.split()) < 5:
            problems.append(f"{nid}: no termination argument")
        if not loop.until.expr:
            problems.append(f"{nid}: 'until' must be checkable, not {loop.until.kind}")
    return problems


def turn_loop(g: TaskGraph, gs: GraphState, loop_id: str, deps) -> str:
    """One pass of a loop's body has finished. Returns 'exit', 'again', or
    the reason the loop is being stopped."""
    loop = g.loops[loop_id]
    st = gs.loop_state.setdefault(loop_id, LoopState())
    body = g.descendants(loop_id)
    values = ArtifactValues(gs, deps)

    st.iterations += 1
    st.cost_usd = sum(gs.cost.get(i, 0.0) for i in body)
    try:
        measured = loop.progress.measure(values)
        tools = deps.tools if loop.until.kind == "tool_check" else None
        finished = evaluate(loop.until.expr, values, tools, deps.capability)
    except CheckError as exc:
        return f"{loop_id}: cannot be checked ({exc})"
    if st.best is None or loop.progress.improved(st.best, measured):
        st.best, st.iterations_without_progress = measured, 0
    else:
        st.iterations_without_progress += 1
    if finished:
        gs.done.add(loop_id)
        return "exit"
    if reason := loop.guard.check(loop_id, gs):
        return reason
    for i in body:                      # a node can become ready again
        gs.done.discard(i)
        gs.loop_state.pop(i, None)      # a loop inside this one starts over
    return "again"


def close_compound(g: TaskGraph, gs: GraphState, nid: str, deps) -> str:
    """Every leaf under a compound is done. Is the COMPOUND done? Its own
    criterion says, checked against the artifacts that now exist: this is
    where a plan's top-level success condition is finally evaluated."""
    ok, why = satisfies(g.nodes[nid].done_when, ArtifactValues(gs, deps), deps)
    if not ok:
        return f"{nid}: completion criterion not met: {why}"
    gs.done.add(nid)
    return "exit"


class ArtifactValues(dict):
    """The run's artifacts by name, each fetched when an expression asks
    for it. What a compound's criterion and a loop's exit are checked
    against."""

    def __init__(self, gs: GraphState, deps):
        super().__init__()
        self._gs, self._deps = gs, deps

    def __contains__(self, name) -> bool:
        return name in self._gs.artifacts

    def __getitem__(self, name):
        return self._deps.artifacts.fetch(self._gs.artifacts[name])


# ---------------------------------------------------------------------------
# Section 40.3: graphs that change while they run
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GraphMutation:
    kind: Literal["add_subtree", "replace_subtree"]
    nodes: tuple[Node, ...]
    root: str | None = None             # replace_subtree: the node whose subtree goes

    def to_json(self) -> dict:
        return {"kind": self.kind, "root": self.root,
                "nodes": [_node_json(n) for n in self.nodes]}

    @classmethod
    def from_json(cls, doc: dict) -> "GraphMutation":
        return cls(doc["kind"], tuple(Node(**{"parent": None, **n}) for n in doc["nodes"]),
                   doc.get("root"))


class DuplicateNode(Exception):
    pass


class DanglingDependency(Exception):
    pass


class MutationConflict(Exception):
    pass


def apply_mutation(gs: GraphState, g: TaskGraph, m: GraphMutation) -> None:
    """Mutations are validated, then applied whole or not at all. They are
    also EVENTS: the caller records `m` in the transition that applied it,
    so a replayed run rebuilds the same graph (section 39.3.2)."""
    new = {n.id for n in m.nodes}
    doomed = g.descendants(m.root) if m.kind == "replace_subtree" else set()
    if doomed & gs.in_flight:
        raise MutationConflict(sorted(doomed & gs.in_flight))
    kept = set(g.nodes) - doomed
    if len(new) < len(m.nodes) or new & kept:
        raise DuplicateNode(sorted(new & kept) or "twice in one mutation")
    for node in m.nodes:
        if node.parent not in kept | new:
            raise DanglingDependency(f"{node.id}: parent {node.parent}")
        if any(d not in kept | new for d in node.depends_on):
            raise DanglingDependency(node.id)
        # A new node may depend on something already DONE: the artifact
        # is what it gets, and that is usually what you want.
    for nid in kept:
        if any(d in doomed and d not in new for d in g.nodes[nid].depends_on):
            raise DanglingDependency(f"{nid} waits for a node being replaced")

    for nid in doomed:                  # what the replaced nodes did is no
        del g.nodes[nid]                # longer part of the plan
        g.loops.pop(nid, None)
        for record in (gs.done, gs.failed, gs.skipped):
            record.discard(nid)
        gs.attempts.pop(nid, None)
        gs.rounds.pop(nid, None)
    for node in m.nodes:
        g.add(node)


def rebuild_graph(events) -> TaskGraph:
    """The structure, from the log: the graph as created, then every
    mutation in the order it was applied. Never from re-asking a model."""
    g = None
    for e in events:
        if e.kind == "graph_created":
            g = graph_from_json(e.payload["graph"])
        elif e.kind == "graph_mutated":
            apply_mutation(GraphState(""), g, GraphMutation.from_json(e.payload["mutation"]))
    if g is None:
        raise LookupError("no graph_created event in this run's log")
    return g


# ---------------------------------------------------------------------------
# Section 40.6: resuming and restarting
# ---------------------------------------------------------------------------

def reconcile_graph(gs: GraphState, g: TaskGraph, deps) -> None:
    for node_id in list(gs.in_flight):
        node = g.nodes[node_id]
        if node.tool == SUBAGENT:
            spawn_child(node, gs, deps)                    # a no-op if it exists;
            continue                                       # the child knows the rest
        effect = deps.tools.effect_class(node.tool)
        if effect == Effect.READ:
            gs.reset_to_ready(node_id)                     # harmless; redo
        elif deps.tools.has_verify(node.tool):
            settle_verified(node, gs, deps)                # ask the far side
        elif deps.tools.is_idempotent(node.tool):
            gs.reset_to_ready(node_id)                     # same key; the far side dedups
        else:
            gs.mark_needs_human(node_id, "in flight at crash, cannot verify")


def node_call(node: Node, gs: GraphState, arguments: dict | None = None) -> ToolCall:
    """The call a node makes. Its id is the node and the round, so a retry
    of the same round has the same idempotency key and the next pass of a
    loop has a new one."""
    return ToolCall(id=f"{node.id}#{gs.rounds.get(node.id, 0)}", name=node.tool,
                    arguments=node.args if arguments is None else arguments)


def settle_verified(node: Node, gs: GraphState, deps) -> None:
    """Ask the far side whether an in-flight node's effect happened. No: it
    is ready again, and that was not an attempt. Yes: it is done, with the
    artifacts the verifier could describe; if it declared artifacts and
    they cannot be recovered, a person decides, because re-running it to
    get them would repeat the effect."""
    inputs = {name: deps.artifacts.fetch(gs.artifacts[name]) for name in node.consumes}
    call = node_call(node, gs, bind(node.args, inputs))
    rec = EffectRecord(run_id=gs.run_id, step=0, tool=node.tool,
                       fingerprint=call_fingerprint(call),
                       idempotency_key=idempotency_key(gs.run_id, call),
                       effect_class=deps.tools.effect_class(node.tool), at=now())
    found = deps.tools.verify(rec)
    if not found.found:
        gs.reset_to_ready(node.id)
        return
    result = parse_result(found.detail)
    produced = {}
    for spec in node.produces:
        value = extract(result, spec.name)
        if isinstance(result, str) or (spec.schema and not validates(value, spec.schema)):
            gs.mark_needs_human(node.id, f"it ran before the crash; its output "
                                         f"{spec.name!r} was not captured")
            return
        produced[spec.name] = deps.artifacts.put(gs.run_id, spec.name, value)
    gs.apply(node.id, Outcome.done(node.id, artifacts=produced))


def content_key(node: Node, gs: GraphState, deps) -> str:
    """Identifies the WORK, not the attempt. Two nodes with the same key
    would produce the same artifacts, so one may reuse the other's."""
    h = hashlib.sha256()
    h.update(node.tool.encode())
    h.update(canonical_json(node.args).encode())
    h.update(deps.tools.version(node.tool).encode())    # a tool change invalidates,
    for name in sorted(node.consumes):                  # and so does its model (7.4.2)
        h.update(gs.artifacts[name].sha256.encode())    # input CONTENT, not names
    return h.hexdigest()


def reusable(node: Node, key: str, deps) -> Outcome | None:
    """The cached outcome for this work, if reusing it is sound."""
    if deps.index is None or deps.tools.effect_class(node.tool) != Effect.READ:
        return None                     # an effect is not reusable from a cache
    cached = deps.index.lookup(key)
    if cached is None or {a.name for a in node.produces} - cached.keys():
        return None
    return Outcome.reused(node.id, cached)


class ArtifactIndex:
    """content key -> the artifacts that work produced. Global, not per
    run: the payoff is largest across runs (section 40.6.1). For work that
    is an effect it remembers only THAT it was done and by which run, which
    is what a restart needs in order to ask before doing it again."""

    def __init__(self):
        self._d: dict[str, dict[str, ArtifactRef]] = {}
        self._effects: dict[str, str] = {}

    def lookup(self, key: str) -> dict[str, ArtifactRef] | None:
        return self._d.get(key)

    def record(self, key: str, artifacts: dict[str, ArtifactRef]) -> None:
        self._d[key] = dict(artifacts)

    def effect_done_by(self, key: str) -> str | None:
        return self._effects.get(key)

    def record_effect(self, key: str, run_id: str) -> None:
        self._effects.setdefault(key, run_id)


def restart(prev: TaskGraph, changes: dict[str, dict]) -> TaskGraph:
    """A restarted run is a NEW run over the changed graph. Nothing is
    marked reusable here: the executor asks the index as it reaches each
    node, when that node's inputs exist and its key can be computed."""
    g = prev.copy()
    for node_id, args in changes.items():
        g.nodes[node_id].args = {**g.nodes[node_id].args, **args}
    return g


# ---------------------------------------------------------------------------
# Section 40.7: the executor
# ---------------------------------------------------------------------------

@dataclass
class GraphConfig:
    max_parallel_per_run: int = 4
    budget_usd: float = float("inf")
    repeat_effects: bool = False        # on a restart: repeat without asking?


@dataclass
class GraphDeps:
    tools: Any                          # durable.ToolPlane
    artifacts: ArtifactStore
    capability: Capability | None = None
    pool: WorkerPool | None = None
    runtime: Any = None                 # creates and reads child runs (40.5)
    index: ArtifactIndex | None = None  # content key -> artifacts (40.6.1)
    expand: Callable[[Node, dict], GraphMutation | None] | None = None   # 40.3


class GraphExecutor:
    def __init__(self, deps, cfg: GraphConfig):
        self.deps, self.cfg = deps, cfg
        self.events: list[tuple[str, dict]] = []    # what this tick did, for the log

    def advance(self, g: TaskGraph, gs: GraphState) -> list[Node]:
        """ONE tick, called once per transition by the worker loop of
        section 40.6. Returns the nodes to start, and the caller starts
        them AFTER it has committed this tick: in flight is an intent
        (section 39.3.1)."""
        self.events = []
        # 1. Harvest anything that finished since the last tick.
        for node_id, outcome in self.harvest(g, gs):
            gs.apply(node_id, outcome)
            self.record(g, gs, node_id, outcome)
            if outcome.failed and gs.attempts[node_id] < g.nodes[node_id].max_attempts:
                gs.reset_to_ready(node_id)               # retry in place
            elif outcome.failed:
                gs.skip_dependents(g, node_id)           # section 40.1
            elif outcome.mutation:
                self.mutate(g, gs, outcome.mutation)     # section 40.3

        # 2. Boundaries BEFORE scheduling. A compound whose leaves are all
        #    done has its own criterion checked, and a loop is turned, before
        #    anything downstream can see it as finished; a runaway cycle
        #    cannot get another slot past its cap.
        for nid in sorted((n.id for n in g.compounds()), key=g.depth, reverse=True):
            if not self.pass_complete(g, gs, nid):                   # inner first
                continue
            verdict = (turn_loop(g, gs, nid, self.deps) if nid in g.loops   # 40.2
                       else close_compound(g, gs, nid, self.deps))          # 32.1
            self.note("boundary", node=nid, verdict=verdict)
            if verdict not in ("exit", "again"):
                self.stop(g, gs, nid, verdict)

        # 3. Schedule what is ready, up to the run's own parallelism cap.
        held = gs.in_flight | gs.failed | gs.skipped | gs.needs_human.keys()
        ready = [n for n in g.ready(gs.done) if n.id not in held]
        tail = longest_tail(g)                                       # section 35.4
        ready.sort(key=lambda n: (-tail[n.id], n.est_steps))
        starting = []
        for node in self.admit(ready, g, gs):
            if node.tool == SUBAGENT:
                gs.children[node.id] = child_run_id(node, gs)        # section 40.5
            else:
                key = gs.keys[node.id] = content_key(node, gs, self.deps)
                if cached := reusable(node, key, self.deps):
                    gs.apply(node.id, cached)                        # section 40.6.1
                    self.record(g, gs, node.id, cached)
                    continue
                if earlier := self.repeats(node, key, gs):           # an effect, and
                    gs.mark_needs_human(node.id, earlier)            # done before: ask
                    continue
            gs.in_flight.add(node.id)
            starting.append(node)

        # 4. Deadlock check: nothing ready, nothing running, not finished.
        if not gs.in_flight and not ready and not gs.finished(g):
            gs.stopped = gs.blocked_reason(g)
        return starting

    def admit(self, ready: list[Node], g: TaskGraph, gs: GraphState) -> list[Node]:
        """Bounded three ways. The per-run cap is what stops a 400-node
        fan-out from consuming every worker."""
        slots = min(self.deps.pool.free_slots(),
                    self.cfg.max_parallel_per_run - len(gs.in_flight))
        # A run near its budget should not start eight more expensive nodes.
        left = self.cfg.budget_usd - gs.spent_usd - sum(
            g.nodes[i].est_cost_usd for i in gs.in_flight)
        admitted = []
        for node in ready[:max(slots, 0)]:
            if node.est_cost_usd > left:
                if not gs.in_flight and not admitted:
                    gs.stopped = (f"budget: {node.id} is estimated at "
                                  f"${node.est_cost_usd:.2f} and ${max(left, 0):.2f} is left")
                break
            left -= node.est_cost_usd
            admitted.append(node)
        return admitted

    def start(self, nodes: list[Node], g: TaskGraph, gs: GraphState) -> None:
        """After the caller's commit. A subagent node becomes a child run,
        and the parent holds no worker while it runs (section 40.5)."""
        for node in nodes:
            if node.tool == SUBAGENT:
                spawn_child(node, gs, self.deps)
            else:
                self.deps.pool.submit(node, partial(run_node, node, gs, self.deps))

    # --- not printed ---------------------------------------------------------
    def note(self, kind: str, **payload) -> None:
        self.events.append((kind, payload))

    def harvest(self, g: TaskGraph, gs: GraphState) -> list[tuple[str, Outcome]]:
        """Pool results, then children that have reached a terminal state.
        A result for a node that is no longer in flight (it was replaced, or
        reconciled by hand) is dropped: the graph has moved on."""
        out = [(nid, o) for nid, o in self.deps.pool.drain() if nid in gs.in_flight]
        for node_id, child_id in list(gs.children.items()):
            child = self.deps.runtime.get(child_id)
            if child.terminal:
                out.append((node_id, outcome_from_child(g.nodes[node_id], child, gs,
                                                        self.deps)))
        return out

    def record(self, g: TaskGraph, gs: GraphState, node_id: str, outcome: Outcome) -> None:
        """Log the outcome and, for pure work that succeeded, index it under
        the key computed when the node was started."""
        self.note("node_finished", node=node_id, status=outcome.status, error=outcome.error,
                  key=gs.keys.get(node_id, ""))
        node = g.nodes[node_id]
        if outcome.status != "done" or self.deps.index is None \
                or node.tool == SUBAGENT or node_id not in gs.keys:
            return
        if self.deps.tools.effect_class(node.tool) == Effect.READ:
            self.deps.index.record(gs.keys[node_id], outcome.artifacts)
        else:
            self.deps.index.record_effect(gs.keys[node_id], gs.run_id)

    def repeats(self, node: Node, key: str, gs: GraphState) -> str:
        """Would starting this node repeat an effect another run already
        had, with identical inputs? Then it is not ours to decide."""
        if self.deps.index is None or self.cfg.repeat_effects or node.id in gs.approved \
                or self.deps.tools.effect_class(node.tool) == Effect.READ:
            return ""
        earlier = self.deps.index.effect_done_by(key)
        if earlier is None or earlier == gs.run_id:
            return ""
        return (f"run {earlier} already did this with the same inputs; "
                f"doing it again would repeat the effect")

    def mutate(self, g: TaskGraph, gs: GraphState, m: GraphMutation) -> None:
        try:
            apply_mutation(gs, g, m)
        except (DuplicateNode, DanglingDependency, MutationConflict) as exc:
            self.note("mutation_refused", error=f"{type(exc).__name__}: {exc}")
            return
        self.note("graph_mutated", mutation=m.to_json())

    def pass_complete(self, g: TaskGraph, gs: GraphState, nid: str) -> bool:
        """Every leaf under this compound is done, and nobody has yet said
        what that means."""
        if nid in gs.done | gs.failed | gs.skipped:
            return False
        body = [i for i in g.descendants(nid) if g.nodes[i].kind == "primitive"]
        return bool(body) and all(i in gs.done for i in body)

    def stop(self, g: TaskGraph, gs: GraphState, nid: str, reason: str) -> None:
        """A compound that did not meet its criterion, or a loop its guard
        stopped: failed, and nothing that waits for it runs."""
        gs.failed.add(nid)
        gs.errors[nid] = reason
        gs.skip_dependents(g, nid)


def longest_tail(g: TaskGraph) -> dict[str, float]:
    """For each leaf, the estimated work on the longest chain of nodes that
    wait for it, itself included. The leaf with the longest tail is on the
    critical path (section 35.4): delaying it delays everything."""
    edges, _ = _order_edges(g)
    memo: dict[tuple, float] = {}
    for start in edges:                 # iterative post-order; plans can be deep
        stack = [(start, iter(edges[start]))]
        on_path = {start}
        while stack:
            v, it = stack[-1]
            if v in memo:
                stack.pop()
                on_path.discard(v)
                continue
            for w in it:
                if w not in memo and w not in on_path:
                    stack.append((w, iter(edges[w])))
                    on_path.add(w)
                    break
            else:
                own = g.nodes[v[0]].est_steps if v[1] == "e" and \
                    g.nodes[v[0]].kind == "primitive" else 0
                memo[v] = own + max((memo.get(w, 0.0) for w in edges[v]), default=0.0)
                stack.pop()
                on_path.discard(v)
    return {nid: memo[(nid, "s")] for nid in g.nodes}


# ---------------------------------------------------------------------------
# Section 40.5: a node that is a whole run
# ---------------------------------------------------------------------------

def child_run_id(node: Node, gs: GraphState) -> str:
    """Derived, not generated: the parent, the node, the round and the
    attempt. The parent's checkpoint can name the child before the child
    exists, creating it twice is creating it once, and a retry of a failed
    child is a new child."""
    return f"{gs.run_id}.{node.id}.{gs.rounds.get(node.id, 0)}.{gs.attempts.get(node.id, 0)}"


def spawn_child(node: Node, gs: GraphState, deps) -> None:
    """Create the child run, under the id the parent has already recorded.
    The parent then waits for an event, not for a function to return."""
    a = node.args
    deps.runtime.create_run(
        run_id=gs.children[node.id], task=node.goal,
        parent_run_id=gs.run_id, parent_node_id=node.id,
        capability=deps.capability.narrow(              # section 23.2.2
            tools=set(a["tools"]) if "tools" in a else None,
            resources=set(a["resources"]) if "resources" in a else None,
            ttl=a.get("deadline_s")),
        budget_share=float(a.get("budget_share", 0.25)))    # section 18.3


def outcome_from_child(node: Node, child, gs: GraphState, deps) -> Outcome:
    """The parent sees only what the child hands back: one value per
    artifact the node declared, taken from the child's answer."""
    if not child.completed:
        return Outcome.fail(node.id, f"child run {child.run_id}: {child.failure_reason}")
    result = parse_result(child.answer or "")
    produced = {}
    for spec in node.produces:
        value = extract(result, spec.name)
        if spec.schema and not validates(value, spec.schema):
            return Outcome.fail(node.id, f"child run {child.run_id}: artifact "
                                         f"{spec.name} does not match its schema")
        produced[spec.name] = deps.artifacts.put(gs.run_id, spec.name, value)
    return Outcome.done(node.id, artifacts=produced, cost_usd=child.cost_usd)


# ---------------------------------------------------------------------------
# A driver with no store, for tests and scripts. graphrun.py is the real one.
# ---------------------------------------------------------------------------

def drive(g: TaskGraph, deps, cfg: GraphConfig | None = None, gs: GraphState | None = None,
          *, run_id: str = "run", max_ticks: int = 100_000, on_tick=None) -> GraphState:
    """Tick until the graph is finished, stopped, or waiting on something
    this process cannot provide (a child run, a person). Returns the state;
    `gs.log` is every event the executor noted, in order."""
    ex = GraphExecutor(deps, cfg or GraphConfig())
    gs = gs or GraphState(run_id)
    gs.log = getattr(gs, "log", [])
    for tick in range(max_ticks):
        starting = ex.advance(g, gs)
        gs.log += ex.events
        if on_tick:
            on_tick(tick, g, gs, starting)
        ex.start(starting, g, gs)           # after the "commit"
        if gs.stopped or gs.finished(g):
            break
        if not deps.pool._live:
            if gs.children:                 # children run elsewhere; give them a turn
                if deps.runtime.pump() == 0:
                    break
                continue
            if not starting and not ex.events:
                break                       # nothing happened and nothing can
        deps.pool.wait(timeout=30)
    return gs
