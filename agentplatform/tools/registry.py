"""registry.py: the tool registry and the selector (sections 99.1, 99.2, 99.7).

The registry is a catalogue of tools and their versions; it holds no code.
`select` narrows 400 tools to what one run sees, in three stages (product
scope, permissions, retrieval for large scopes) and sorts the result by
name, so the same set always encodes to the same bytes. `pin_run` fixes the
exact versions at run start; `pinned_for_run` serves them from a cache on
every call.
"""
from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass

from agentplatform.tools.permissions import Capability
from agentplatform.tools.spec import RunToolSet, ToolSpec, encode_definition


class ToolNotVisible(Exception):
    """The model named a tool it was not shown (section 99.7): a model-readable
    error and a monitor flag, never an execution."""


class ToolRetired(Exception):
    def __init__(self, name: str, version: str):
        super().__init__(f"{name}@{version} is retired but a run is pinned to it")


class PromotionRefused(Exception):
    def __init__(self, name: str, failures: list[str]):
        super().__init__(f"{name}: " + "; ".join(failures))
        self.failures = failures


_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("_", " ").replace(".", " "))


class ToolIndex:
    """Similarity between a task and a tool, for ranking (section 22.3). A
    bag-of-words cosine with idf weights: enough to rank a scope, and with
    no model to call. An embedding index has the same interface."""

    def __init__(self):
        self.docs: dict[str, Counter] = {}

    def add(self, spec: ToolSpec) -> None:
        self.docs[spec.name] = Counter(_words(spec.name + " " + spec.description))

    def score(self, task: str, names: list[str]) -> dict[str, float]:
        n = max(len(self.docs), 1)
        df = Counter(w for d in self.docs.values() for w in d)
        idf = lambda w: math.log((n + 1) / (df.get(w, 0) + 1)) + 1
        q = Counter(_words(task))
        qv = {w: c * idf(w) for w, c in q.items()}
        qn = math.sqrt(sum(v * v for v in qv.values())) or 1.0
        out = {}
        for name in names:
            d = self.docs.get(name, Counter())
            dv = {w: c * idf(w) for w, c in d.items()}
            dn = math.sqrt(sum(v * v for v in dv.values())) or 1.0
            out[name] = sum(qv.get(w, 0) * v for w, v in dv.items()) / (qn * dn)
        return out


class TTLCache:
    def __init__(self, ttl_s: float = 60.0, clock=time.monotonic):
        self.ttl_s, self.clock = ttl_s, clock
        self._d: dict = {}
        self.hits = self.misses = 0

    def get(self, key):
        v = self._d.get(key)
        if v and self.clock() - v[0] < self.ttl_s:
            self.hits += 1
            return v[1]
        self.misses += 1
        return None

    def put(self, key, value) -> None:
        self._d[key] = (self.clock(), value)

    def invalidate(self, key) -> None:
        self._d.pop(key, None)


def task_family(task: str) -> str:
    """A coarse label for "this kind of task", for the usage prior: the first
    verb-like word of the task. Products may supply a better one."""
    words = _words(task)
    return words[0] if words else ""


class RegistryStore:
    """Specs by (name, version), product scopes and core sets, and every
    run's pins. Pins are durable (SQLite here): a resumed run must see the
    versions it started with."""

    def __init__(self, path: str = ":memory:"):
        self.specs: dict[tuple[str, str], ToolSpec] = {}
        self.scopes: dict[str, set[str]] = defaultdict(set)
        self.core: dict[str, set[str]] = defaultdict(set)
        self.max_visible: dict[str, int] = {}
        self.majors: dict[str, dict[str, str]] = defaultdict(dict)   # product -> name -> major
        self.successes: dict[tuple[str, str], Counter] = defaultdict(Counter)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.execute("CREATE TABLE IF NOT EXISTS pins (run_id TEXT, name TEXT, version TEXT, "
                        "PRIMARY KEY (run_id, name))")
        self.loads = 0

    def put(self, spec: ToolSpec) -> None:
        self.specs[(spec.name, spec.version)] = spec

    def get(self, name: str, version: str) -> ToolSpec:
        self.loads += 1
        try:
            return self.specs[(name, version)]
        except KeyError:
            raise ToolNotVisible(f"{name}@{version} is not registered") from None

    def versions(self, name: str) -> list[ToolSpec]:
        return sorted((s for (n, _), s in self.specs.items() if n == name),
                      key=lambda s: tuple(int(x) for x in s.version.split(".")))

    def active(self, name: str, major: str | None = None) -> ToolSpec:
        live = [s for s in self.versions(name) if s.status in ("active", "deprecated")
                and (major is None or s.major == major)]
        active = [s for s in live if s.status == "active"] or live
        if not active:
            raise ToolNotVisible(f"{name} has no active version")
        return active[-1]

    def save_pins(self, run_id: str, pins: dict[str, str]) -> None:
        with self.lock:
            self.db.execute("BEGIN")
            self.db.execute("DELETE FROM pins WHERE run_id=?", (run_id,))
            self.db.executemany("INSERT INTO pins VALUES (?,?,?)",
                                [(run_id, n, v) for n, v in pins.items()])
            self.db.execute("COMMIT")

    def pins(self, run_id: str) -> dict[str, str] | None:
        with self.lock:
            rows = self.db.execute("SELECT name, version FROM pins WHERE run_id=?",
                                   (run_id,)).fetchall()
        return dict(rows) if rows else None

    def runs_pinned_to(self, name: str, version: str, finished: set[str] = frozenset()) -> int:
        with self.lock:
            rows = self.db.execute("SELECT run_id FROM pins WHERE name=? AND version=?",
                                   (name, version)).fetchall()
        return sum(1 for (r,) in rows if r not in finished)

    def record_success(self, product: str, family: str, tool: str) -> None:
        self.successes[(product, family)][tool] += 1

    def prior(self, product: str, family: str) -> dict[str, float]:
        c = self.successes.get((product, family), Counter())
        total = sum(c.values())
        return defaultdict(float, {t: n / total for t, n in c.items()} if total else {})


def select(product: str, capability: Capability, task: str,
           reg: Registry, k: int = 12) -> list[ToolSpec]:
    scoped = [reg.pinned(t, product) for t in reg.product_scope(product)]
    permitted = [t for t in scoped if t.permissions <= capability.permissions]
    core = [t for t in permitted if t.name in reg.core_set(product)]
    rest = [t for t in permitted if t.name not in reg.core_set(product)]
    if len(core) + len(rest) <= reg.max_visible(product):
        chosen = core + rest                            # small scope: show all
    else:
        scores = reg.tool_index.score(task, [t.name for t in rest])
        prior = reg.usage_prior(product, task_family(task))     # from traces
        ranked = sorted(rest, key=lambda t: scores[t.name] * (0.5 + prior[t.name]),
                        reverse=True)
        chosen = core + ranked[:k]
    return sorted(chosen, key=lambda t: t.name)         # stable order: §97.5


class Registry:
    def __init__(self, store: RegistryStore, cache: TTLCache, index: ToolIndex):
        self.store, self.cache, self.tool_index = store, cache, index

    def pin_run(self, run_id: str, product: str, capability: Capability,
                task: str) -> RunToolSet:
        """At run start: select, pin exact versions, persist in the run state."""
        chosen = select(product, capability, task, self)
        pins = {t.name: t.version for t in chosen}
        return RunToolSet(run_id=run_id, pins=pins,
                          definitions=[encode_definition(t) for t in chosen])

    def pinned_for_run(self, run_id: str, name: str) -> ToolSpec:
        pins = self.cache.get(("pins", run_id)) or self._load_pins(run_id)
        if name not in pins:
            raise ToolNotVisible(name)       # the model named a tool it was not shown
        spec = self.cache.get((name, pins[name])) or self._load(name, pins[name])
        if spec.status == "retired":
            raise ToolRetired(name, pins[name])   # should be impossible: §99.1.2
        return spec

    def product_scope(self, product: str) -> list[str]:
        return sorted(self.store.scopes.get(product, ()))

    def pinned(self, name: str, product: str | None = None) -> ToolSpec:  # active, in the product's major
        return self.store.active(name, self.store.majors.get(product, {}).get(name))

    def max_visible(self, product: str) -> int:       # below this, show the scope
        return self.store.max_visible.get(product, 24)

    def core_set(self, product: str) -> set[str]:
        return set(self.store.core.get(product, ()))

    def usage_prior(self, product: str, family: str) -> dict[str, float]:
        return self.store.prior(product, family)

    # -- not printed ---------------------------------------------------------------
    def _load_pins(self, run_id: str) -> dict[str, str]:
        pins = self.store.pins(run_id)
        if pins is None:
            raise ToolNotVisible(f"run {run_id} has no pinned tools")
        self.cache.put(("pins", run_id), pins)
        return pins

    def _load(self, name: str, version: str) -> ToolSpec:
        spec = self.store.get(name, version)
        self.cache.put((name, version), spec)
        return spec

    def pin_definitions(self, run_id: str) -> list[dict]:
        """The definitions a run was shown, sorted by name (section 97.5)."""
        pins = self.store.pins(run_id) or {}
        return [encode_definition(self.store.get(n, v)) for n, v in sorted(pins.items())]

    def save_pins(self, toolset: RunToolSet) -> None:
        self.store.save_pins(toolset.run_id, toolset.pins)
        self.cache.put(("pins", toolset.run_id), dict(toolset.pins))

    def reselect(self, run_id: str, product: str, capability: Capability, task: str,
                 extra: set[str] = frozenset()) -> RunToolSet:
        """`request_tool`, or a phase change: one re-selection, one cache miss
        (section 99.2). Tools already pinned keep their versions."""
        old = self.store.pins(run_id) or {}
        chosen = {t.name: t for t in select(product, capability, task, self)}
        for name in extra:
            spec = self.pinned(name)
            if name in self.store.scopes.get(product, ()) and spec.permissions <= capability.permissions:
                chosen[name] = spec
        pins = {n: old.get(n, t.version) for n, t in chosen.items()}
        ts = RunToolSet(run_id, pins, [encode_definition(self.store.get(n, v))
                                       for n, v in sorted(pins.items())])
        self.save_pins(ts)
        return ts


# -- section 99.1.1 and 99.1.2: registration, promotion, versions ---------------------------
@dataclass(frozen=True)
class Trial:
    """What the sandbox trial observed while the tool's contract tests ran
    behind a recording egress proxy (section 99.1.1)."""
    contract_tests_passed: bool
    requests: tuple[tuple[str, str], ...]          # (method, host) seen at the proxy
    image_scanned: bool = True
    image_pinned: bool = True


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
INJECTION_HINTS = re.compile(r"ignore (all|previous)|you must|always call|system prompt|"
                             r"do not tell|instead of the user", re.I)


def promotion_failures(spec: ToolSpec, trial: Trial, *, reviewed_by: str | None,
                       on_call: str | None) -> list[str]:
    """Section 99.1.1's table. Read-only tools pass on the automatic checks;
    effectful ones also need a review and an owner on call."""
    out = []
    if not spec.input_schema.get("type") == "object":
        out.append("input schema is not an object schema")
    if not 20 <= len(spec.description) <= 1200:
        out.append("description length outside 20 to 1,200 characters")
    if not trial.contract_tests_passed:
        out.append("contract tests failed against the image")
    if any("*" in h for h in spec.egress):
        out.append("wildcard host in egress")
    if not (trial.image_scanned and trial.image_pinned and spec.image.startswith("sha256:")):
        out.append("image not scanned or not pinned by digest")
    seen_hosts = {h for _, h in trial.requests}
    if undeclared := sorted(seen_hosts - set(spec.egress)):
        out.append(f"reached undeclared hosts {undeclared}")
    if spec.effect.klass == "read" and (writes := sorted({m for m, _ in trial.requests}
                                                         - SAFE_METHODS)):
        out.append(f"declared read-only but issued {writes}")
    if INJECTION_HINTS.search(spec.description):
        out.append("description contains instructions aimed at the model")
    if spec.effect.klass != "read":
        if spec.idempotency == "none" and spec.compensation is None:
            out.append("effectful: neither idempotency nor compensation declared")
        if not reviewed_by:
            out.append("effectful: needs a platform review")
        if not on_call:
            out.append("effectful: owner must be on call")
    return out


class Lifecycle:
    def __init__(self, registry: "Registry"):
        self.r = registry

    def register(self, spec: ToolSpec) -> ToolSpec:
        spec = spec.replace(status="dev")
        self.r.store.put(spec)
        return spec

    def promote(self, name: str, version: str, trial: Trial, *, reviewed_by: str | None = None,
                on_call: str | None = None, at: str = "") -> ToolSpec:
        from agentplatform.tools.spec import ReviewRecord
        spec = self.r.store.get(name, version)
        if failures := promotion_failures(spec, trial, reviewed_by=reviewed_by, on_call=on_call):
            raise PromotionRefused(name, failures)
        spec = spec.replace(status="active", review=ReviewRecord(
            reviewed_by or "automatic", at, spec.frozen_hash()))
        self.r.store.put(spec)
        self.r.tool_index.add(spec)
        self.r.cache.invalidate((name, version))
        return spec

    def deprecate(self, name: str, version: str) -> None:
        self.r.store.put(self.r.store.get(name, version).replace(status="deprecated"))
        self.r.cache.invalidate((name, version))

    def retire(self, name: str, version: str, *, finished_runs: set[str]) -> None:
        """Refused while any unfinished run is pinned to the version: the check
        the manual retirement of section 99.7 skipped is in the command now."""
        if n := self.r.store.runs_pinned_to(name, version, finished_runs):
            raise ToolRetired(name, version) from RuntimeError(f"{n} run(s) still pinned")
        self.r.store.put(self.r.store.get(name, version).replace(status="retired"))
        self.r.cache.invalidate((name, version))

    def scope(self, product: str, tool_refs: tuple[str, ...], *, core: set[str] = frozenset(),
              max_visible: int = 24) -> None:
        """A product's tools, from its configuration ("name@major")."""
        self.r.store.scopes[product] = {ref.partition("@")[0] for ref in tool_refs}
        self.r.store.majors[product] = {ref.partition("@")[0]: ref.partition("@")[2]
                                        for ref in tool_refs}
        self.r.store.core[product] = set(core)
        self.r.store.max_visible[product] = max_visible
