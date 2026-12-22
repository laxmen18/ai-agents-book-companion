"""taskgraph.py: the plan representation used from here to Chapter 40.

Chapter 32. Printed in the book: Node, Artifact, Criterion, the six methods
of TaskGraph (as signatures), should_decompose, verify_plan, the four
detectors of section 32.7, HierarchicalPlanner and DECOMPOSE_PROMPT. The rest
of this file is what those listings call and the book describes in prose.

One thing here is a stand-in. `similarity` is lexical (an overlap coefficient
over content words), because this repository has no embedding model. Section
32.7's thresholds were checked against it on the chapter's examples; if you
swap in an embedding cosine, recalibrate them.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any, Literal

from model import ask


@dataclass
class Node:
    id: str
    parent: str | None                   # None for the root
    kind: Literal["compound", "primitive"]
    goal: str                            # one sentence, in the task's terms

    # Primitive nodes only: what to actually do.
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)

    # The contract with the rest of the graph.
    depends_on: list[str] = field(default_factory=list)
    produces: list[Artifact] = field(default_factory=list)
    consumes: list[str] = field(default_factory=list)   # artifact names

    # The part that makes section 32.1's arithmetic work.
    done_when: "Criterion" = field(default_factory=lambda: Criterion.model_says())

    est_steps: int = 1
    est_cost_usd: float = 0.0
    max_attempts: int = 3

    # --- not printed ---------------------------------------------------------
    def __post_init__(self):
        """Accept the JSON form. A node arrives from a file, from a repair
        patch or from a model, and in all three its artifacts and criterion
        are dictionaries."""
        self.produces = [a if isinstance(a, Artifact) else Artifact(**a)
                         for a in self.produces or []]
        if not isinstance(self.done_when, Criterion):
            self.done_when = criterion_from(self.done_when) or Criterion.model_says()
        self.depends_on = list(self.depends_on or [])
        self.consumes = list(self.consumes or [])
        self.args = dict(self.args or {})


@dataclass(frozen=True)
class Artifact:
    name: str                            # 'converted_rows', 'patch', 'report'
    kind: str                            # 'file' | 'value' | 'record' | 'none'
    schema: dict | None = None           # validated on production


@dataclass(frozen=True)
class Criterion:
    """How we know a node is done. Ordered by how much we should trust it."""
    kind: Literal["assertion", "tool_check", "artifact_valid", "model_says"]
    expr: str | None = None              # for assertion / tool_check

    @staticmethod
    def model_says() -> "Criterion":
        return Criterion(kind="model_says")


CRITERION_KINDS = ("assertion", "tool_check", "artifact_valid", "model_says")


def criterion_from(spec) -> Criterion | None:
    """A criterion from whatever the planner wrote: a dictionary, or a line
    such as 'assertion: len(batches) == 8'. None when it wrote nothing usable,
    so that the caller chooses the default and it is visible that it did."""
    if isinstance(spec, Criterion):
        return spec
    if isinstance(spec, dict) and spec.get("kind") in CRITERION_KINDS:
        return Criterion(kind=spec["kind"], expr=spec.get("expr") or None)
    if isinstance(spec, str) and spec.strip():
        kind, _, expr = spec.strip().partition(" ")
        kind = kind.rstrip(":")
        if kind in CRITERION_KINDS:
            return Criterion(kind=kind, expr=expr.strip(" :") or None)
    return None


# ---------------------------------------------------------------------------
# The graph
# ---------------------------------------------------------------------------

class TaskGraph:
    nodes: dict[str, Node]
    root: str
    unresolved: list[Problem]        # what verification could not fix, section 32.6
    loops: dict[str, "Loop"]         # declared on compound nodes, section 40.2

    def __init__(self, nodes: dict[str, Node], root: str):
        self.nodes = dict(nodes)
        self.root = root
        self.unresolved: list[Problem] = []      # set by the planner's repair
        self.loops: dict[str, Any] = {}          # compound id -> Loop (section 40.2)

    @classmethod
    def empty(cls) -> "TaskGraph":
        return cls(nodes={}, root="")

    # --- the six methods section 32.3 prints -------------------------------
    def children(self, nid: str) -> list[Node]:
        return [n for n in self.nodes.values() if n.parent == nid]

    def ancestors(self, nid: str) -> list[Node]:       # root-first
        out, seen = [], {nid}
        cur = self.nodes[nid].parent
        while cur is not None and cur in self.nodes and cur not in seen:
            seen.add(cur)                         # a parent cycle must not hang us
            out.append(self.nodes[cur])
            cur = self.nodes[cur].parent
        return out[::-1]

    def primitives(self) -> list[Node]:
        return [n for n in self.nodes.values() if n.kind == "primitive"]

    def compounds(self) -> list[Node]:
        return [n for n in self.nodes.values() if n.kind == "compound"]

    def ready(self, done: set[str]) -> list[Node]:
        """Primitives whose dependencies are satisfied and whose consumed
        artifacts exist. This is the only method Chapter 40 needs.

        A node inherits what its ancestors wait for: nothing under 'convert
        the batches' may start before the snapshot that 'convert the batches'
        consumes. A compound counts as done when it is in `done` or when every
        primitive beneath it is, so a caller may track leaves only.
        """
        finished = {nid for nid in self.nodes if self.finished(nid, done)}
        producers = self._producers()
        out = []
        for n in self.primitives():
            if n.id in done:
                continue
            chain = self.ancestors(n.id) + [n]
            if all(d in finished for x in chain for d in x.depends_on) and \
               all(any(p in finished for p in self.sources(x.id, a, producers))
                   for x in chain for a in x.consumes):
                out.append(n)
        return out

    def artifacts_in_scope(self, nid: str) -> list[Artifact]:
        """Produced by anything this node could depend on. Passed into
        decomposition so siblings do not re-derive each other's work.

        "Could depend on" has an exact meaning: waiting for that node would
        not create a cycle. That rules out this node's ancestors and
        descendants and everything already waiting for it."""
        edges, _ = _order_edges(self)
        after, frontier = set(), [(nid, "s")]
        while frontier:
            for w in edges[frontier.pop()]:
                if w not in after:
                    after.add(w)
                    frontier.append(w)
        out, seen = [], set()
        for n in self.nodes.values():
            if n.id == nid or (n.id, "e") in after:
                continue
            for a in n.produces:
                if a.name not in seen:
                    seen.add(a.name)
                    out.append(a)
        return out

    # --- not printed ---------------------------------------------------------
    def _producers(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for n in self.nodes.values():
            for a in n.produces:
                out.setdefault(a.name, []).append(n.id)
        return out

    def sources(self, nid: str, artifact: str,
                producers: dict[str, list[str]] | None = None) -> list[str]:
        """Whose completion makes `artifact` exist, as far as node `nid` is
        concerned. A compound may promise what a node beneath it makes; from
        outside, the artifact exists when the COMPOUND is finished, and from
        inside, when the node that makes it is. So: the outermost producers
        that are not `nid` or one of its ancestors."""
        mine = {a.id for a in self.ancestors(nid)} | {nid}
        cands = [p for p in (producers or self._producers()).get(artifact, [])
                 if p not in mine]
        inner = {p for p in cands
                 if any(a.id in cands for a in self.ancestors(p))}
        return [p for p in cands if p not in inner]

    def add(self, node: Node) -> Node:
        if node.id in self.nodes:
            raise ValueError(f"node id {node.id!r} is already in the graph")
        self.nodes[node.id] = node
        if not self.root and node.parent is None:
            self.root = node.id
        return node

    def new_id(self) -> str:
        used = [int(m.group(1)) for k in self.nodes if (m := re.fullmatch(r"n(\d+)", k))]
        return f"n{max(used, default=-1) + 1}"

    def resolve(self, ref) -> str:
        """The node a planner's reference means: an id, else the producer of
        an artifact by that name, else the most recent node with that goal.
        An unresolved reference is returned as written; structural_checks
        reports it, which is better than guessing here."""
        ref = str(ref)
        if ref in self.nodes:
            return ref
        for n in reversed(list(self.nodes.values())):
            if any(a.name == ref for a in n.produces):
                return n.id
        wanted = _norm(ref)
        for n in reversed(list(self.nodes.values())):
            if _norm(n.goal) == wanted:
                return n.id
        return ref

    def descendants(self, nid: str) -> set[str]:
        out, stack = set(), [nid]
        while stack:
            for c in self.children(stack.pop()):
                if c.id not in out:
                    out.add(c.id)
                    stack.append(c.id)
        return out

    def depth(self, nid: str) -> int:
        return len(self.ancestors(nid))

    def remove_subtree(self, nid: str) -> list[str]:
        """Remove a node and everything under it. Nothing waits for a node
        that no longer exists, so its id leaves every depends_on; an artifact
        only it produced is NOT quietly forgiven, and structural_checks will
        say who still consumes it."""
        if nid == self.root:
            raise ValueError("cannot remove the root; that is abandoning the plan")
        if nid not in self.nodes:
            raise KeyError(nid)
        gone = self.descendants(nid) | {nid}
        for g in gone:
            del self.nodes[g]
        for n in self.nodes.values():
            n.depends_on = [d for d in n.depends_on if d not in gone]
        return sorted(gone)

    def copy(self) -> "TaskGraph":
        g = TaskGraph(copy.deepcopy(self.nodes), self.root)
        g.unresolved = list(self.unresolved)
        g.loops = dict(self.loops)
        return g

    def to_json(self) -> str:
        """Section 32.3's form: a flat list with parent links, one node to a
        line and defaults left out, so that two plans diff line by line."""
        rows = ",\n".join(" " + json.dumps(_node_json(n)) for n in self.nodes.values())
        loops = "" if not self.loops else ', "loops": ' + json.dumps(
            {k: _plain(v) for k, v in self.loops.items()})
        return f'{{"root": {json.dumps(self.root)}, "nodes": [\n{rows}\n]{loops}}}'

    @classmethod
    def from_json(cls, text: str | dict, loop=None) -> "TaskGraph":
        """`loop` turns a loop's JSON back into Chapter 40's Loop; without
        it, loops are kept as the dictionaries they were written as."""
        doc = json.loads(text) if isinstance(text, str) else text
        g = cls(nodes={n["id"]: Node(**{"parent": None, **n}) for n in doc["nodes"]},
                root=doc["root"])
        g.loops = {k: loop(v) if loop else v for k, v in doc.get("loops", {}).items()}
        return g

    def finished(self, nid: str, done: set[str]) -> bool:
        """Is this node over? A leaf when it is in `done`; a compound when it
        is, or when it has leaves and every one of them is."""
        if nid in done:
            return True
        n = self.nodes.get(nid)
        if n is None or n.kind == "primitive":
            return False
        leaves = [d for d in self.descendants(nid) if self.nodes[d].kind == "primitive"]
        return bool(leaves) and all(d in done for d in leaves)


def _plain(o):
    return asdict(o) if hasattr(o, "__dataclass_fields__") else o


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9_]+", s.lower()))


_DEFAULTS = {f.name: (f.default_factory() if callable(getattr(f, "default_factory", None))
                      and f.name != "done_when" else f.default)
             for f in fields(Node) if f.name not in ("id", "parent", "kind", "goal")}


def _node_json(n: Node) -> dict:
    out: dict[str, Any] = {"id": n.id, "parent": n.parent, "kind": n.kind, "goal": n.goal}
    for name, default in _DEFAULTS.items():
        value = getattr(n, name)
        if name == "done_when":
            if value.kind != "model_says":
                out[name] = {k: v for k, v in asdict(value).items() if v is not None}
        elif name == "produces":
            if value:
                out[name] = [{k: v for k, v in asdict(a).items() if v is not None}
                             for a in value]
        elif value != default:
            out[name] = value
    return out


# ---------------------------------------------------------------------------
# Section 32.5: when to stop
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PlannerConfig:
    max_depth: int = 3
    primitive_step_threshold: int = 3     # at or below this, do not even probe
    usd_per_step: float = 0.04            # for nodes the planner did not price


def should_decompose(node: Node, planner, depth: int, cfg) -> bool:
    if depth >= cfg.max_depth:
        return False                              # hard stop, section 32.5
    if node.est_steps <= cfg.primitive_step_threshold:
        return False                              # cheap check first
    probe = planner.decompose(node, dry_run=True) # one call, cached
    if len(probe) <= 1:
        return False                              # it is already atomic
    if _is_restatement(probe, node):
        return False                              # section 32.7's failure 4
    return True


def depth_limited(g: TaskGraph, cfg) -> list[str]:
    """Leaves that are leaves only because the recursion was stopped: at the
    depth limit, and estimated well above what a leaf should be. Section 32.5
    says not to stop silently; this is how the planner's caller finds out."""
    return [n.id for n in g.primitives()
            if g.depth(n.id) >= cfg.max_depth
            and n.est_steps > cfg.primitive_step_threshold]


# ---------------------------------------------------------------------------
# Section 32.6: verifying a plan before executing it
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    node_id: str
    kind: str
    detail: Any = None

    def render(self) -> str:
        detail = "; ".join(map(str, self.detail)) if isinstance(self.detail, list) \
            else ("" if self.detail is None else str(self.detail))
        return f"{self.node_id}: {self.kind}" + (f": {detail}" if detail else "")


@dataclass(frozen=True)
class PlanBudget:
    max_usd: float


COMPLETENESS_PROMPT = """Here is a goal and the subtasks intended to achieve it.

If every subtask is completed successfully, is the goal achieved?
Answer only: what would still be missing, as a list. Empty list if nothing.

Do not evaluate whether the subtasks are good, only whether they are
sufficient. Do not suggest improvements.

GOAL: {goal}
SUBTASKS: {subtasks}

Return JSON: {{"missing": ["..."]}}"""


def verify_plan(g: TaskGraph, registry, budget) -> list[Problem]:
    problems: list[Problem] = []

    # 1. Structural. Free.
    problems += structural_checks(g)         # acyclic, parents exist,
                                             # every consumed artifact is produced

    # 2. Feasibility. Free: every primitive names a tool that exists,
    #    with arguments its schema accepts.
    for n in g.primitives():
        if n.tool not in registry:
            problems.append(Problem(n.id, "no such tool", n.tool))
        elif err := validate_args(registry[n.tool], n.args):
            problems.append(Problem(n.id, "arguments", err))

    # 3. Cost. Free.
    est = sum(n.est_cost_usd for n in g.primitives())
    if est > budget.max_usd:
        problems.append(Problem(g.root, "over budget",
                                f"{est:.2f} > {budget.max_usd:.2f}"))

    # 4. Section 32.7's detectors. Free.
    problems += [Problem(nid, "phantom", "produces nothing and nothing checks it")
                 for nid in phantoms(g)]
    if over_decomposed(g):
        problems.append(Problem(g.root, "over-decomposed",
                                f"{len(g.nodes)} nodes"))

    # 5. Completeness. One model call per compound node, and the only
    #    check here that is not free.
    for n in g.compounds():
        verdict = parse_json(ask(
            COMPLETENESS_PROMPT, goal=n.goal,
            subtasks=[c.goal for c in g.children(n.id)]).message.content)
        if verdict["missing"]:
            problems.append(Problem(n.id, "incomplete", verdict["missing"]))

    return problems


def structural_checks(g: TaskGraph) -> list[Problem]:
    """Everything about a plan that can be wrong without reading a word of it.

    The order check works on two points per node, its start and its end. A
    child starts after its parent starts and the parent ends after its
    children end; a dependency or a consumed artifact puts the other node's
    END before this node's START. A cycle in that relation is a plan that
    cannot run, and when one of its edges is an artifact it is section 32.7's
    dependency inversion: the consumer is placed before its producer.
    """
    problems: list[Problem] = []
    nodes = g.nodes

    if g.root not in nodes:
        return [Problem(g.root, "no root", "the graph's root is not one of its nodes")]
    for n in nodes.values():
        if n.id == g.root:
            if n.parent is not None:
                problems.append(Problem(n.id, "root has a parent", n.parent))
            continue
        if n.parent is None:
            problems.append(Problem(n.id, "second root", "only the root may have no parent"))
        elif n.parent not in nodes:
            problems.append(Problem(n.id, "parent does not exist", n.parent))
        elif nodes[n.parent].kind != "compound":
            problems.append(Problem(n.id, "parent is primitive", n.parent))
    for n in g.compounds():
        if not g.children(n.id):
            problems.append(Problem(n.id, "compound with no subtasks",
                                    "decompose it or make it primitive"))

    producers: dict[str, list[str]] = {}
    for n in nodes.values():
        for a in n.produces:
            producers.setdefault(a.name, []).append(n.id)
    for name, ids in producers.items():
        # A compound and a node beneath it may both declare an artifact: the
        # parent promises it, the child makes it. Anything else is ambiguous.
        tops = [i for i in ids if not any(j != i and i in g.descendants(j) for j in ids)]
        if len(tops) > 1:
            problems.append(Problem(tops[1], "artifact produced twice",
                                    f"{name!r} by {sorted(tops)}"))

    for n in g.compounds():
        # What a compound declares, something beneath it has to make. The
        # executor checks the compound's criterion against real artifacts,
        # and a promise nobody keeps is an artifact that never exists.
        below = {a.name for d in g.descendants(n.id) for a in nodes[d].produces}
        for a in n.produces:
            if g.children(n.id) and a.name not in below:
                problems.append(Problem(n.id, "promises an artifact nothing beneath it makes",
                                        a.name))

    for n in nodes.values():
        for d in n.depends_on:
            if d not in nodes:
                problems.append(Problem(n.id, "depends on unknown node", d))
        for a in n.consumes:
            if not g.sources(n.id, a, producers) and \
                    not any(n.id in g.descendants(p) or p == n.id for p in producers.get(a, [])):
                problems.append(Problem(n.id, "consumes an artifact nothing produces", a))

    edges, artifact_edges = _order_edges(g)
    for component in _cycles(edges):
        ids = sorted({i for i, _ in component})
        inverted = [(p, c, a) for p, c, a in artifact_edges
                    if (p, "e") in component and (c, "s") in component]
        if inverted:
            p, c, a = inverted[0]
            problems.append(Problem(c, "dependency inversion",
                                    f"consumes {a!r}, which {p} cannot produce "
                                    f"until {c} has run"))
        else:
            problems.append(Problem(ids[0], "cycle", f"among {ids}"))
    return problems


def _order_edges(g: TaskGraph):
    """The order a graph implies, on two points per node: ('s')tart and
    ('e')nd. An edge u -> v says u happens before v."""
    nodes = g.nodes
    producers: dict[str, list[str]] = {}
    for n in nodes.values():
        for a in n.produces:
            producers.setdefault(a.name, []).append(n.id)
    edges: dict[tuple, set[tuple]] = {(i, p): set() for i in nodes for p in ("s", "e")}
    artifact_edges: list[tuple[str, str, str]] = []           # producer, consumer, name
    for n in nodes.values():
        edges[(n.id, "s")].add((n.id, "e"))
        if n.parent in nodes:
            edges[(n.parent, "s")].add((n.id, "s"))
            edges[(n.id, "e")].add((n.parent, "e"))
        for d in n.depends_on:
            if d in nodes:
                edges[(d, "e")].add((n.id, "s"))
        for a in n.consumes:
            # From outside a compound, wait for the compound; from inside,
            # for the node that makes it (TaskGraph.sources). A node that
            # consumes what only it or an ancestor declares waits for
            # itself, which is the cycle structural_checks reports.
            for p in g.sources(n.id, a, producers) or \
                    [p for p in producers.get(a, []) if p == n.id or n.id in g.descendants(p)]:
                edges[(p, "e")].add((n.id, "s"))
                artifact_edges.append((p, n.id, a))
    return edges, artifact_edges


def _cycles(edges: dict[tuple, set[tuple]]) -> list[set[tuple]]:
    """Strongly connected components with more than one vertex (Tarjan,
    iterative, because a plan with 2,000 nodes should not hit the recursion
    limit in a verifier)."""
    index: dict[tuple, int] = {}
    low: dict[tuple, int] = {}
    on_stack: set[tuple] = set()
    stack: list[tuple] = []
    out: list[set[tuple]] = []
    counter = 0
    for start in edges:
        if start in index:
            continue
        work = [(start, iter(sorted(edges[start])))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter
                    counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(edges[w]))))
                    break
                if w in on_stack:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    component = set()
                    while True:
                        w = stack.pop()
                        on_stack.discard(w)
                        component.add(w)
                        if w == v:
                            break
                    if len(component) > 1:
                        out.append(component)
    return out


_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
               "array": list, "object": dict}


def validate_args(tool, args: dict) -> str | None:
    """Arguments against a tool's JSON Schema, at the depth a plan needs:
    required names, unknown names, the type and enum of each top-level value.
    A string that is a reference to an artifact ('${name}') is taken on trust;
    its value does not exist yet."""
    schema = tool.schema or {}
    props = schema.get("properties", {})
    errors = [f"missing {name!r}" for name in schema.get("required", []) if name not in args]
    for name, value in args.items():
        if name not in props:
            if props and schema.get("additionalProperties") is False:
                errors.append(f"unknown argument {name!r}")
            continue
        if isinstance(value, str) and value.startswith("${"):
            continue
        want = props[name].get("type")
        py = _JSON_TYPES.get(want)
        if py and (not isinstance(value, py) or (isinstance(value, bool) and want != "boolean")):
            errors.append(f"{name!r} should be {want}, got {type(value).__name__}")
        elif "enum" in props[name] and value not in props[name]["enum"]:
            errors.append(f"{name!r} must be one of {props[name]['enum']}")
    return "; ".join(errors) or None


def parse_json(text: str | None) -> dict:
    """The object in a model's reply. Tolerates a code fence and prose around
    it; raises ValueError, with the text, when there is no object to find."""
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    start = text.find("{")
    if start < 0:
        raise ValueError(f"no JSON object in model output: {text[:120]!r}")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed JSON in model output: {exc}") from None
    if not isinstance(obj, dict):
        raise ValueError("model output is not a JSON object")
    return obj


# ---------------------------------------------------------------------------
# Section 32.7: the four failure modes, each with a detector
# ---------------------------------------------------------------------------

OVERHEAD_STEPS_PER_NODE = 1.0


def over_decomposed(g: TaskGraph) -> bool:
    work = sum(n.est_steps for n in g.primitives())
    overhead = len(g.nodes) * OVERHEAD_STEPS_PER_NODE      # ~1.0, fitted
    return overhead > work * 1.5


def phantoms(g: TaskGraph) -> list[str]:
    return [n.id for n in g.primitives()
            if not n.produces and n.done_when.kind == "model_says"]


def _is_restatement(subtasks: list[str], node: Node) -> bool:
    if len(subtasks) == 1:
        return similarity(subtasks[0], node.goal) > 0.85
    joined = " ".join(subtasks)
    return similarity(joined, node.goal) > 0.9 and len(joined) < len(node.goal) * 1.6


_STOP = frozenset("""a an and are as at be by do each every for from if in into is it its
of on or so that the then this to up we with all any""".split())


def _content_words(s: str) -> set[str]:
    words = set()
    for w in re.findall(r"[a-z0-9]+", s.lower()):
        if w in _STOP:
            continue
        for suffix in ("ations", "ation", "ing", "ed", "es", "s"):   # crude, on purpose
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                break
        words.add(w[:-1] if w.endswith("e") and len(w) > 4 else w)
    return words


def similarity(a: str, b: str) -> float:
    """Overlap coefficient over content words: the share of the shorter
    text's vocabulary that the longer one also uses. 1.0 for a paraphrase by
    deletion, which is what a restated goal usually is."""
    wa, wb = _content_words(a), _content_words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


# ---------------------------------------------------------------------------
# Section 32.8: the planner
# ---------------------------------------------------------------------------

DECOMPOSE_PROMPT = """Break this goal into subtasks.

GOAL: {goal}
THIS SITS UNDER: {ancestors}
ALREADY AVAILABLE (produced by other subtasks): {sibling_artifacts}
TOOLS: {available_tools}
STRATEGY: {strategy}

Rules:
  - Between 2 and 7 subtasks, or one per part when the split is over data.
    If you would write 1, the goal is already atomic: return 1 and set
    may_decompose false.
  - Every subtask must either name a tool or be further decomposable.
    If neither is true, do not include it.
  - Every subtask must produce something: a file, a value, a record, or a
    checkable change. A subtask that produces nothing is not a subtask.
  - Say how each one is checked. Prefer an assertion over an artifact, then
    a tool call, and only use a judgement call if neither is possible.
  - "after" names what must come first: an earlier subtask's goal, word for
    word, or an artifact that must exist.
  - Do not restate the goal. If your subtasks together just say the goal
    again, decompose differently or return 1 subtask.

Return JSON: {{"subtasks": [{{"goal", "may_decompose", "tool", "args",
"produces": [{{"name", "kind"}}], "consumes": ["artifact name"],
"after": ["..."], "done_when": {{"kind", "expr"}}, "est_steps"}}]}}"""

PRIMITIVE_PROMPT = """This task will be carried out as one call to one tool.

TASK: {goal}
TOOLS: {tools}

Choose the tool and its arguments. Say what the call produces and how to
check that it worked: prefer an assertion over what it produces, then a tool
call, and a judgement only if neither is possible. If no tool here can do the
task, set "tool" to null; do not pick the nearest one.

Return JSON: {{"tool", "args", "produces": [{{"name", "kind"}}],
"done_when": {{"kind", "expr"}}}}"""

REPAIR_PROMPT = """This plan was checked before execution and has problems.

PLAN: {plan}

PROBLEMS:
{problems}

{note}

Return JSON: {{"changes": [
  {{"op": "add", "node": {{"id", "parent", "kind", "goal", "tool", "args", ...}}}},
  {{"op": "modify", "id": "...", "fields": {{"...": "..."}}}},
  {{"op": "remove", "id": "..."}}],
 "cannot_fix": ["problem, and why"]}}"""

STRATEGIES = {
    "procedural": ("procedural: list the steps of the known process, in the order "
                   "they are done"),
    "data-driven": ("data-driven: if the work partitions over data (per file, per "
                    "customer, per batch), one subtask per part; otherwise the steps "
                    "in order"),
    "goal-directed": ("goal-directed: start from the check that must pass and list "
                      "what must be true for it to hold"),
}


class HierarchicalPlanner:
    def __init__(self, model: str, registry, cfg: PlannerConfig):
        self.model, self.registry, self.cfg = model, registry, cfg
        self._probe_cache: dict[str, list[dict]] = {}

    def plan(self, goal: str, budget) -> TaskGraph:
        root = Node(id="n0", parent=None, kind="compound", goal=goal,
                    est_steps=self.cfg.primitive_step_threshold + 1)   # unknown: probe
        g = self._graph = TaskGraph(nodes={root.id: root}, root=root.id)
        self._expand(g, root, depth=0)
        self._estimate(g)
        problems = verify_plan(g, self.registry, budget)          # section 32.6
        if problems:
            g = self._repair(g, problems, budget)                 # one round
        return g

    def _expand(self, g: TaskGraph, node: Node, depth: int) -> None:
        if node.kind == "primitive" or \
                not should_decompose(node, self, depth, self.cfg):     # section 32.5
            self._make_primitive(g, node)
            return
        children = []
        for spec in self._decompose(node, g, depth):
            child = Node(id=g.new_id(), parent=node.id,
                         kind="compound" if spec.get("may_decompose") else "primitive",
                         goal=spec["goal"],
                         tool=spec.get("tool"), args=spec.get("args", {}),
                         consumes=spec.get("consumes", []),
                         produces=[Artifact(**a) for a in spec.get("produces", [])],
                         depends_on=[g.resolve(d) for d in spec.get("after", [])],
                         done_when=(criterion_from(spec.get("done_when"))
                                    or Criterion.model_says()),
                         est_steps=spec.get("est_steps", 1))
            children.append(g.add(child))
        for child in children:          # only now, so that each decomposition
            self._expand(g, child, depth + 1)       # sees what its siblings produce

    def _decompose(self, node: Node, g: TaskGraph, depth: int) -> list[dict]:
        cached = self._probe_cache.pop(node.id, None)
        if cached is not None:
            return cached                       # the section 32.5 probe, reused
        strategy = self._choose_strategy(node, depth)             # section 32.2
        out = parse_json(ask(
            DECOMPOSE_PROMPT, model=self.model,
            goal=node.goal,
            strategy=strategy,
            available_tools=self.registry.summary(),
            ancestors=[a.goal for a in g.ancestors(node.id)],     # for coherence
            sibling_artifacts=g.artifacts_in_scope(node.id),
        ).message.content)
        return out["subtasks"]

    def _make_primitive(self, g: TaskGraph, node: Node) -> None:
        """A leaf must name a tool and a completion criterion, or it is
        section 32.7's phantom."""
        node.kind = "primitive"
        if node.tool is not None:
            return                              # its parent's decomposition named it
        spec = parse_json(ask(PRIMITIVE_PROMPT, model=self.model,
                              goal=node.goal,
                              tools=self.registry.summary()).message.content)
        node.tool, node.args = spec["tool"], spec.get("args", {})
        if not node.produces and spec.get("produces"):
            node.produces = [Artifact(**a) for a in spec["produces"]]
        node.done_when = criterion_from(spec.get("done_when")) or node.done_when

    def _repair(self, g: TaskGraph, problems: list[Problem], budget) -> TaskGraph:
        """One round. A loop here spends the budget on a plan that may be
        impossible; section 15.4.3's damping argument, at plan time."""
        patch = parse_json(ask(
            REPAIR_PROMPT, model=self.model,
            plan=g.to_json(),
            problems=[p.render() for p in problems],
            note=("Fix only what is listed. Do not restructure the plan. "
                  "If a problem cannot be fixed, say so and leave it.")
        ).message.content)

        fixed = g.copy()
        try:
            for change in patch["changes"]:
                if change["op"] == "add":
                    fixed.add(Node(**change["node"]))
                elif change["op"] == "modify":
                    fixed.nodes[change["id"]] = replace(fixed.nodes[change["id"]],
                                                        **change["fields"])
                elif change["op"] == "remove":
                    fixed.remove_subtree(change["id"])
        except (KeyError, TypeError, ValueError):
            g.unresolved = problems             # a patch that does not apply
            return g                            # changes nothing

        remaining = verify_plan(fixed, self.registry, budget)
        if remaining:
            # Surface, do not loop. The caller decides: execute with known
            # gaps, escalate, or abandon.
            fixed.unresolved = remaining
        return fixed

    # --- not printed ---------------------------------------------------------
    def decompose(self, node: Node, dry_run: bool = False) -> list[str]:
        """Section 32.5's probe: the goals a decomposition of `node` would
        have. It IS the real decomposition call, with the same context, and
        with dry_run its result is kept so that _expand does not pay twice."""
        g = self._graph
        specs = self._decompose(node, g, g.depth(node.id))
        if dry_run:
            self._probe_cache[node.id] = specs
        return [str(s.get("goal", "")) for s in specs]

    def _choose_strategy(self, node: Node, depth: int) -> str:
        """Section 32.2: procedural at the top, data-driven in the middle,
        goal-directed wherever something must be verified."""
        if depth == 0:
            return STRATEGIES["procedural"]
        if node.done_when.kind in ("assertion", "tool_check"):
            return STRATEGIES["goal-directed"]
        return STRATEGIES["data-driven"]

    def _estimate(self, g: TaskGraph) -> None:
        """Price the leaves the planner did not, then roll both estimates up,
        so a compound's numbers are the sum of what is under it and not
        whatever the model guessed before it had decomposed anything."""
        def visit(nid: str) -> tuple[int, float]:
            n = g.nodes[nid]
            kids = g.children(nid)
            if not kids:
                if not n.est_cost_usd:
                    n.est_cost_usd = round(n.est_steps * self.cfg.usd_per_step, 4)
                return n.est_steps, n.est_cost_usd
            totals = [visit(c.id) for c in kids]
            n.est_steps = sum(s for s, _ in totals)
            n.est_cost_usd = round(sum(c for _, c in totals), 4)
            return n.est_steps, n.est_cost_usd
        visit(g.root)
