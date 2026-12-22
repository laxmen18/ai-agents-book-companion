"""migration.py: Chapter 32's running example, small enough to run.

"Migrate 400 customers from billing v2 to v3": a billing system that lives in
a dictionary, seven tools over it, and a scripted planner model that answers
the chapter's four prompts the way section 32.4.2 does by hand. With
`flaws`, the model makes the mistakes section 32.7 lists, so the detectors
have something to detect.

    world = World()
    registry = make_registry(world)
    fakes.use(fakes.PolicyTransport(PlannerModel()), prefix="")
    g = HierarchicalPlanner("fake-planner", registry, PlannerConfig()).plan(GOAL, PlanBudget(5.0))
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter

import fakes
from durable import Capability, Effect, Outcome as Found, ToolPlane
from tools import Tool, ToolRegistry

GOAL = "migrate 400 customers from billing v2 to v3"
CONVERT = "convert all customers in batches of 50"
BATCH = 50


class World:
    """The far side: two billing tables and a switch.

    For Chapter 40 it also counts. `effects` is the ground truth a crash
    test compares against (how many times each write really happened),
    `peak` is the most calls that were ever in progress at once, `delay`
    makes a call take long enough for that to mean something, and `fail`
    makes the named call fail its first n times.
    """

    def __init__(self, customers: int = 400, delay: float = 0.0):
        self.v2 = {i: 1_000 + i for i in range(customers)}     # customer -> cents
        self.v3: dict[int, int] = {}
        self.snapshot: str | None = None
        self.batches: list[list[int]] = []
        self.validated: set[int] = set()
        self.verified: set[int] = set()
        self.v2_enabled = True
        self.calls: list[str] = []
        self.effects: Counter = Counter()
        self.seen_keys: dict[str, str] = {}
        self.fail: dict[str, int] = {}
        self.delay = delay
        self.peak = 0
        self._now = 0
        self._lock = threading.Lock()

    def _enter(self, what: str) -> None:
        with self._lock:
            self.calls.append(what)
            self._now += 1
            self.peak = max(self.peak, self._now)
            failing = self.fail.get(what, 0)
            if failing:
                self.fail[what] = failing - 1
        try:
            if self.delay:
                time.sleep(self.delay)
            if failing:
                raise RuntimeError(f"{what}: injected failure")
        finally:
            with self._lock:
                self._now -= 1

    def _once(self, key: str | None, what: str, do) -> str:
        """A write that deduplicates on its idempotency key, as section 20.3
        asks of the far side: a second call with the same key returns the
        first call's result and does nothing."""
        with self._lock:
            if key is not None and key in self.seen_keys:
                return self.seen_keys[key]
        out = do()
        with self._lock:
            self.effects[what] += 1
            if key is not None:
                self.seen_keys[key] = out
        return out

    # Each tool returns JSON text, as every tool in this repository does.
    def snapshot_tables(self, tables: list, idempotency_key: str | None = None) -> str:
        self._enter("snapshot_tables")

        def do():
            self.snapshot = "snap_0001"
            return json.dumps({"snapshot_id": self.snapshot})
        return self._once(idempotency_key, "snapshot_tables", do)

    def partition(self, size: int) -> str:
        self._enter("partition")
        ids = sorted(self.v2)
        self.batches = [ids[i:i + size] for i in range(0, len(ids), size)]
        return json.dumps({"batches": len(self.batches)})

    def validate_batch(self, batch: int) -> str:
        self._enter(f"validate_batch({batch})")
        if self.snapshot is None:
            raise RuntimeError("no snapshot: refusing to touch v2 rows")
        self.validated.add(batch)
        return json.dumps({"valid": len(self.batches[batch])})

    def convert_batch(self, batch: int, idempotency_key: str | None = None) -> str:
        self._enter(f"convert_batch({batch})")
        if batch not in self.validated:
            raise RuntimeError(f"batch {batch} was not validated")

        def do():
            for c in self.batches[batch]:
                self.v3[c] = self.v2[c]
            return json.dumps({"converted": len(self.batches[batch])})
        return self._once(idempotency_key, f"convert_batch({batch})", do)

    def verify_batch(self, batch: int) -> str:
        self._enter(f"verify_batch({batch})")
        ok = all(self.v3.get(c) == self.v2[c] for c in self.batches[batch])
        if ok:
            self.verified.add(batch)
        return json.dumps({"ok": ok})

    def count_rows(self) -> str:
        self._enter("count_rows")
        return json.dumps({"converted_rows": len(self.v3)})

    def reconcile_totals(self) -> str:
        self._enter("reconcile_totals")
        return json.dumps({"difference_cents": sum(self.v2.values()) - sum(self.v3.values())})

    def endpoint_status(self, version: str) -> str:
        return json.dumps({"enabled": self.v2_enabled if version == "v2" else True})

    def disable_endpoints(self, version: str, idempotency_key: str | None = None) -> str:
        """NOT idempotent on purpose: the key is accepted and ignored, as a
        legacy admin API would. Reconciliation has to ask instead."""
        self._enter("disable_endpoints")
        if sum(self.v2.values()) != sum(self.v3.values()):
            raise RuntimeError("v2 and v3 do not reconcile; refusing to disable v2")
        self.v2_enabled = False
        self.effects["disable_endpoints"] += 1
        return json.dumps({"disabled": version})


def _obj(required: list[str], **props) -> dict:
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}


def make_registry(world: World) -> ToolRegistry:
    batch = {"batch": {"type": "integer"}}
    return ToolRegistry([
        Tool("snapshot_tables", "Snapshot the named tables. Returns snapshot_id.",
             _obj(["tables"], tables={"type": "array"}), world.snapshot_tables),
        Tool("partition", "Split the v2 customers into batches of `size`.",
             _obj(["size"], size={"type": "integer"}), world.partition),
        Tool("validate_batch", "Check one batch's v2 rows are convertible.",
             _obj(["batch"], **batch), world.validate_batch),
        Tool("convert_batch", "Write one validated batch into v3.",
             _obj(["batch"], **batch), world.convert_batch),
        Tool("verify_batch", "Compare one batch's v3 rows with v2.",
             _obj(["batch"], **batch), world.verify_batch),
        Tool("count_rows", "How many customers have a v3 row.", _obj([]), world.count_rows),
        Tool("reconcile_totals", "Difference between v2 and v3 totals, in cents.",
             _obj([]), world.reconcile_totals),
        Tool("disable_endpoints", "Turn off the endpoints of a billing version.",
             _obj(["version"], version={"type": "string", "enum": ["v2"]}),
             world.disable_endpoints),
        Tool("endpoint_status", "Whether a billing version's endpoints are enabled.",
             _obj(["version"], version={"type": "string"}), world.endpoint_status),
    ])


def make_plane(world: World, *, verify_disable: bool = True) -> ToolPlane:
    """The same tools with what Chapter 40 needs declared: each tool's
    effect class, and a way to ask the far side about the one write that
    does not deduplicate."""
    read, write = Effect(Effect.READ), Effect(Effect.WRITE, idempotent_with_key=True)
    verifiers = {"disable_endpoints": lambda rec: Found(
        not world.v2_enabled, json.dumps({"disabled": "v2"}))} if verify_disable else {}
    return ToolPlane(
        make_registry(world),
        effects={"snapshot_tables": write, "partition": read, "validate_batch": read,
                 "convert_batch": write, "verify_batch": read, "reconcile_totals": read,
                 "count_rows": read,
                 "endpoint_status": read,
                 "disable_endpoints": Effect(Effect.DESTRUCTIVE)},
        verifiers=verifiers)


def capability(plane: ToolPlane, run_id: str = "run") -> Capability:
    return Capability(run_id=run_id, principal="ops",
                      tools=frozenset(d["name"] for d in plane.registry.definitions()),
                      resources=frozenset(), limits={}, expires_at=time.time() + 3600)


# ---------------------------------------------------------------------------
# The scripted planner
# ---------------------------------------------------------------------------

def _top_level(flaws: frozenset) -> list[dict]:
    steps = [
        {"goal": "snapshot the v2 billing tables", "may_decompose": False,
         "tool": "snapshot_tables", "args": {"tables": ["billing_v2"]},
         "produces": [{"name": "snapshot_id", "kind": "value"}],
         "done_when": {"kind": "artifact_valid"}, "est_steps": 1},
        {"goal": "partition customers into batches of 50", "may_decompose": False,
         "tool": "partition", "args": {"size": BATCH},
         "produces": [{"name": "batches", "kind": "value"}],
         "done_when": {"kind": "assertion", "expr": "batches == 8"}, "est_steps": 1},
        {"goal": CONVERT, "may_decompose": True,
         "consumes": ["snapshot_id", "batches"],
         "produces": [{"name": "converted_rows", "kind": "value"}],
         "done_when": {"kind": "assertion", "expr": "converted_rows == 400"},
         "est_steps": 32},
        {"goal": "reconcile totals between v2 and v3", "may_decompose": False,
         "tool": "reconcile_totals", "args": {},
         "consumes": ["converted_rows"],
         "produces": [{"name": "difference_cents", "kind": "value"}],
         "done_when": {"kind": "assertion", "expr": "difference_cents == 0"},
         "est_steps": 1},
        {"goal": "disable v2 endpoints", "may_decompose": False,
         "tool": "disable_endpoints", "args": {"version": "v2"},
         "after": ["reconcile totals between v2 and v3"],
         "done_when": 'tool_check not endpoint_status("v2").enabled', "est_steps": 1},
    ]
    if "phantom" in flaws:              # section 32.4.2's step 6, kept instead of dropped
        steps.append({"goal": "monitor for 24 hours", "may_decompose": False,
                      "tool": None, "est_steps": 3})
    if "wrong_tool" in flaws:
        steps[4]["tool"] = "disable_endpoint"
    if "no_reconcile" in flaws:
        del steps[3]
    if "inverted" in flaws:             # the snapshot is said to need the conversion
        steps[0]["consumes"] = ["converted_rows"]
    return steps


def _batches(n: int = 400 // BATCH, total: int = 400) -> list[dict]:
    return [{"goal": f"migrate batch {i}", "may_decompose": True,
             "produces": [{"name": f"converted_batch_{i}", "kind": "record"}],
             "done_when": {"kind": "tool_check", "expr": f"verify_batch({i}).ok"},
             "est_steps": 4} for i in range(n)] + [
            {"goal": "count the converted rows", "may_decompose": False,
             "tool": "count_rows", "args": {},
             "consumes": [f"converted_batch_{i}" for i in range(n)],
             "produces": [{"name": "converted_rows", "kind": "value"}],
             "done_when": {"kind": "assertion", "expr": f"converted_rows == {total}"},
             "est_steps": 1}]


def _one_batch(i: int, size: int = BATCH) -> list[dict]:
    return [
        {"goal": f"validate batch {i}", "may_decompose": False,
         "tool": "validate_batch", "args": {"batch": i},
         "produces": [{"name": f"valid_{i}", "kind": "value"}],
         "done_when": {"kind": "assertion", "expr": f"valid == {size}"}, "est_steps": 1},
        {"goal": f"convert batch {i}", "may_decompose": False,
         "tool": "convert_batch", "args": {"batch": i}, "consumes": [f"valid_{i}"],
         "produces": [{"name": f"rows_{i}", "kind": "record"}],
         "done_when": {"kind": "artifact_valid"}, "est_steps": 2},
        {"goal": f"verify batch {i}", "may_decompose": False,
         "tool": "verify_batch", "args": {"batch": i}, "consumes": [f"rows_{i}"],
         "produces": [{"name": f"converted_batch_{i}", "kind": "record"}],
         "done_when": {"kind": "tool_check", "expr": f"verify_batch({i}).ok"},
         "est_steps": 1},
    ]


def _nodes(parent: str, specs: list[dict], prefix: str, kind=None) -> list:
    """Planner-style specs as nodes with chosen ids (for section 40.3's
    run-time expansion, where no planner is in the loop)."""
    from taskgraph import Node
    out = []
    for k, spec in enumerate(specs):
        spec = dict(spec)
        compound = spec.pop("may_decompose", False)
        spec.pop("after", None)
        out.append(Node(id=f"{prefix}{k}", parent=parent,
                        kind="compound" if compound else "primitive",
                        est_cost_usd=0.04 * spec.get("est_steps", 1), **spec))
    return out


def planned(*flaws: str, world: "World | None" = None):
    """Plan the migration with the scripted model. Returns (graph, world,
    tool plane)."""
    import model
    from taskgraph import HierarchicalPlanner, PlanBudget, PlannerConfig
    model.clear_routes()
    world = world or World()
    fakes.use(fakes.PolicyTransport(PlannerModel(*flaws)), prefix="")
    g = HierarchicalPlanner("fake-planner", make_registry(world), PlannerConfig()).plan(
        GOAL, PlanBudget(5.0))
    return g, world, make_plane(world)


def undecomposed(g, world: "World") -> str:
    """Strip the conversion's subtree: the plan as it would be if the
    planner could not know the batch count, with the two criteria that
    assumed it restated in terms of the data. Returns the compound's id."""
    from taskgraph import Criterion
    convert = g.resolve(CONVERT)
    for child in g.children(convert):
        g.remove_subtree(child.id)
    g.nodes[convert].done_when = Criterion("assertion",
                                           f"converted_rows == {len(world.v2)}")
    g.nodes[g.resolve("partition customers into batches of 50")].done_when = \
        Criterion("assertion", "batches >= 1")
    return convert


def expand_batches(g, world: World):
    """Section 40.3: `partition` finishing is what says how many batches
    there are, so its completion is what adds their nodes."""
    from graph import GraphMutation
    convert = g.resolve(CONVERT)

    def expand(node, values):
        if node.tool != "partition":
            return None
        n, total = int(values["batches"]), len(world.v2)
        nodes = _nodes(convert, _batches(n, total), "b")
        for i, parent in enumerate(nodes[:-1]):
            nodes += _nodes(parent.id, _one_batch(i, len(world.batches[i])), f"b{i}_")
        return GraphMutation("add_subtree", tuple(nodes))
    return expand


class PlannerModel:
    """policy(messages) -> response, for fakes.PolicyTransport.

    flaws: any of 'phantom', 'wrong_tool', 'no_reconcile', 'inverted',
    'restates' (the top level just says the goal again), 'atomic' (the top
    level is one step), 'bad_patch' (the repair does not apply), 'no_repair'
    (the repair gives up).
    """

    def __init__(self, *flaws: str):
        self.flaws = frozenset(flaws)
        self.seen: list[str] = []          # which prompt each call was

    def __call__(self, messages: list[dict]) -> dict:
        prompt = messages[-1]["content"]
        if prompt.startswith("Break this goal into subtasks."):
            self.seen.append("decompose")
            return self._reply({"subtasks": self._decompose(_field(prompt, "GOAL"))})
        if prompt.startswith("This task will be carried out as one call"):
            self.seen.append("primitive")
            return self._reply({"tool": None, "args": {}})
        if prompt.startswith("Here is a goal and the subtasks"):
            self.seen.append("complete?")
            goal, subtasks = _field(prompt, "GOAL"), _field(prompt, "SUBTASKS")
            missing = (["nothing compares the v2 and v3 totals after conversion"]
                       if goal == GOAL and "reconcile" not in subtasks else [])
            return self._reply({"missing": missing})
        if prompt.startswith("This plan was checked before execution"):
            self.seen.append("repair")
            return self._reply(self._repair(prompt))
        raise AssertionError(f"the planner model was asked something else: {prompt[:80]!r}")

    def _decompose(self, goal: str) -> list[dict]:
        if goal == GOAL:
            if "restates" in self.flaws:
                return [{"goal": "migrate the customers", "may_decompose": True},
                        {"goal": "from billing v2 to v3", "may_decompose": True}]
            if "atomic" in self.flaws:
                return [{"goal": "run the migration", "may_decompose": False}]
            return _top_level(self.flaws)
        if goal == CONVERT:
            return _batches()
        if m := re.fullmatch(r"migrate batch (\d+)", goal):
            return _one_batch(int(m.group(1)))
        return [{"goal": goal, "may_decompose": False}]

    def _repair(self, prompt: str) -> dict:
        if "no_repair" in self.flaws:
            return {"changes": [], "cannot_fix": ["all of it"]}
        if "bad_patch" in self.flaws:
            return {"changes": [{"op": "modify", "id": "n999", "fields": {"tool": "x"}}]}
        plan = json.loads(prompt[prompt.index('{"root"'):prompt.index("PROBLEMS:")])
        by_goal = {n["goal"]: n["id"] for n in plan["nodes"]}
        changes: list[dict] = []
        if "no such tool: disable_endpoint" in prompt:
            changes.append({"op": "modify", "id": by_goal["disable v2 endpoints"],
                            "fields": {"tool": "disable_endpoints"}})
        if "monitor for 24 hours" in by_goal:
            changes.append({"op": "remove", "id": by_goal["monitor for 24 hours"]})
        if "incomplete" in prompt:
            changes.append({"op": "add", "node": {
                "id": "n_reconcile", "parent": plan["root"], "kind": "primitive",
                "goal": "reconcile totals between v2 and v3",
                "tool": "reconcile_totals", "consumes": ["converted_rows"],
                "produces": [{"name": "difference_cents", "kind": "value"}],
                "done_when": {"kind": "assertion", "expr": "difference_cents == 0"},
                "est_cost_usd": 0.04}})
            changes.append({"op": "modify", "id": by_goal["disable v2 endpoints"],
                            "fields": {"depends_on": ["n_reconcile"]}})
        if "dependency inversion" in prompt:
            changes.append({"op": "modify", "id": by_goal["snapshot the v2 billing tables"],
                            "fields": {"consumes": []}})
        return {"changes": changes}

    @staticmethod
    def _reply(obj: dict) -> dict:
        return fakes.response(content=json.dumps(obj))


def _field(prompt: str, name: str) -> str:
    m = re.search(rf"^{name}: (.*)$", prompt, re.M)
    return m.group(1).strip() if m else ""
