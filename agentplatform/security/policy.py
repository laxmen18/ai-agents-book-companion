"""policy.py: the policy engine, its bundles, and shadow mode (section 101.3).

Chapter 65's evaluator as a library in the kernel. Rules are YAML, first
match wins, and anything no rule matches is denied. A bundle is a product's
rules plus the shared base, compiled, versioned and signed by Platform
Security; the kernel verifies the signature before loading, reports the
version on every decision, keeps the last verified bundle for up to 24 hours
if a new one cannot be had, and refuses runs for a product it holds no
verified bundle for. Cumulative limits are predicates over `PolicyState`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Literal

from agentplatform.sdk.yamlish import loads

Kind = Literal["allow", "deny", "ask"]
STRICTNESS = {"allow": 0, "ask": 1, "deny": 2}


@dataclass(frozen=True)
class Decision:
    kind: Kind
    rule_id: str | None
    bundle_version: str
    approver: str | None = None          # a route, for "ask"
    expires_in_s: float | None = None
    note: str = ""
    record: bool = False                 # allow_and_record

    @property
    def reason(self) -> str:
        return f"rule {self.rule_id or 'default-deny'} in bundle {self.bundle_version}"


@dataclass
class PolicyState:
    """What the engine knows of one run: counts of calls by tool, the run's
    context (the alert, the change request), and whether it has read
    untrusted content. Cumulative limits are evaluated against it."""
    run_id: str = ""
    product: str = ""
    context: dict = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    untrusted: bool = False
    approved: set = field(default_factory=set)      # call hashes a person approved (101.4)

    def record(self, tool: str) -> None:
        self.counts[tool] += 1


class WindowCounters:
    """Counts across runs in a time window, per product (`window.count`)."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.events: dict[tuple[str, str], deque] = defaultdict(deque)

    def add(self, product: str, tool: str) -> None:
        self.events[(product, tool)].append(self.clock())

    def count(self, product: str, tool: str, window_s: float) -> int:
        q, cut = self.events[(product, tool)], self.clock() - window_s
        while q and q[0] < cut:
            q.popleft()
        return len(q)


_COUNT = re.compile(r"^(run|window)\.count\(tool=([\w.]+)(?:,\s*within=(\d+)([smhd]))?\)$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _path(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def _test(value: Any, cond: Any) -> bool:
    if isinstance(cond, dict):
        for op, arg in cond.items():
            if op == "in" and value not in arg:
                return False
            if op == "not_in" and value in arg:
                return False
            if op == "matches" and not (isinstance(value, str) and re.search(arg, value)):
                return False
            if op == "gte" and not (value is not None and value >= arg):
                return False
            if op == "lte" and not (value is not None and value <= arg):
                return False
            if op == "eq" and value != arg:
                return False
            if op not in ("in", "not_in", "matches", "gte", "lte", "eq"):
                raise ValueError(f"unknown operator {op!r}")
        return True
    return value == cond


@dataclass(frozen=True)
class Rule:
    id: str
    when: dict
    then: Any

    def matches(self, call, ctx, state: PolicyState, windows: WindowCounters | None) -> bool:
        for key, cond in self.when.items():
            if key == "tool":
                value = call.name
            elif key.startswith("args."):
                value = _path(call.arguments, key[5:])
            elif key.startswith("context."):
                value = _path(state.context, key[8:])
            elif key == "untrusted":
                value = state.untrusted
            elif m := _COUNT.match(key):
                scope, tool, n, unit = m.groups()
                if scope == "run":
                    value = state.counts[tool]
                else:
                    value = windows.count(ctx.product, tool, int(n) * _UNITS[unit]) if windows else 0
            else:
                raise ValueError(f"rule {self.id}: unknown condition {key!r}")
            if not _test(value, cond):
                return False
        return True

    def decide(self, version: str, state: PolicyState) -> Decision:
        t = self.then
        if t in ("allow", "deny"):
            return Decision(t, self.id, version)
        if t == "allow_and_record":
            return Decision("allow", self.id, version, record=True)
        if isinstance(t, dict) and "approve" in t:
            a = t["approve"]
            route = re.sub(r"\{context\.([\w.]+)\}",
                           lambda m: str(_path(state.context, m.group(1))), a["by"])
            exp = a.get("expires_in")
            secs = None if exp is None else float(exp[:-1]) * _UNITS[exp[-1]]
            return Decision("ask", self.id, version, route, secs, a.get("note", ""))
        raise ValueError(f"rule {self.id}: unknown decision {t!r}")


@dataclass(frozen=True)
class Bundle:
    product: str
    version: str
    rules: tuple[Rule, ...]
    base: str
    signature: str = ""

    def payload(self) -> bytes:
        return json.dumps({"product": self.product, "version": self.version, "base": self.base,
                           "rules": [[r.id, r.when, r.then] for r in self.rules]},
                          sort_keys=True).encode()


def parse_rules(text: str) -> tuple[str, list[Rule]]:
    d = loads(text)
    rules = [Rule(r["id"], r.get("when") or {}, r["then"]) for r in d.get("rules", [])]
    if len({r.id for r in rules}) != len(rules):
        raise ValueError("duplicate rule ids")
    return d.get("base", ""), rules


def compile_bundle(product: str, version: str, product_yaml: str, base_rules: list[Rule],
                   key: bytes) -> Bundle:
    """Product rules first, then the shared base; signed by Platform Security."""
    base, rules = parse_rules(product_yaml)
    b = Bundle(product, version, tuple(rules + base_rules), base)
    sig = hmac.new(key, b.payload(), hashlib.sha256).hexdigest()
    return Bundle(b.product, b.version, b.rules, b.base, sig)


def approved_hash(call) -> str:
    """The same per-call hash the kernel records when an approval covers a call."""
    return hashlib.sha256(json.dumps([call.name, call.arguments], sort_keys=True).encode()
                          ).hexdigest()[:24]


class InvalidBundle(Exception):
    pass


class NoBundle(Exception):
    pass


class Engine:
    """One product's verified bundle, in process. `decide` is pure apart from
    reading the window counters."""

    def __init__(self, bundle: Bundle, windows: WindowCounters | None = None):
        self.bundle, self.windows = bundle, windows

    @property
    def bundle_version(self) -> str:
        return self.bundle.version

    def decide(self, call, ctx, state: PolicyState) -> Decision:
        if approved_hash(call) in state.approved:          # bound by calls_hash (101.4)
            first = next((r for r in self.bundle.rules
                          if r.matches(call, ctx, state, self.windows)), None)
            return Decision("allow", f"{first.id if first else 'default'}+approved",
                            self.bundle.version)
        for rule in self.bundle.rules:
            if rule.matches(call, ctx, state, self.windows):
                return rule.decide(self.bundle.version, state)
        return Decision("deny", None, self.bundle.version, note="no rule matched")


class PolicyLibrary:
    """The kernel's loader: verify, keep the last good bundle up to 24 h,
    refuse a product with none. Implements section 96.5.1's PolicyEngine for
    whichever product the call's context names."""

    def __init__(self, verify_key: bytes, *, max_age_s: float = 24 * 3600, clock=time.time,
                 windows: WindowCounters | None = None):
        self._key, self.max_age_s, self.clock = verify_key, max_age_s, clock
        self.windows = windows or WindowCounters(clock)
        self.engines: dict[str, tuple[float, Engine]] = {}
        self.decisions = Counter()

    def load(self, bundle: Bundle) -> None:
        want = hmac.new(self._key, bundle.payload(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, bundle.signature):
            raise InvalidBundle(f"{bundle.product} {bundle.version}: signature does not verify")
        self.engines[bundle.product] = (self.clock(), Engine(bundle, self.windows))

    def engine(self, product: str) -> Engine:
        got = self.engines.get(product)
        if got is None:
            raise NoBundle(f"no verified policy bundle for {product}")
        loaded_at, eng = got
        if self.clock() - loaded_at > self.max_age_s:
            raise NoBundle(f"{product}'s bundle is older than 24 h; effectful calls denied")
        return eng

    def decide(self, call, ctx, state: PolicyState) -> Decision:
        try:
            d = self.engine(ctx.product).decide(call, ctx, state)
        except NoBundle as e:
            d = Decision("deny", None, "none", note=str(e))
        self.decisions[(ctx.product, d.kind)] += 1
        return d

    def bundle_version_for(self, product: str) -> str:
        return self.engine(product).bundle_version

    @property
    def bundle_version(self) -> str:
        return ",".join(f"{p}:{e.bundle_version}" for p, (_, e) in sorted(self.engines.items()))


@dataclass(frozen=True)
class ShadowDiff:
    total: int
    moved: dict[tuple[str, str], int]          # (live, shadow) -> count
    examples: dict[tuple[str, str], list]

    @property
    def loosening(self) -> bool:
        return any(STRICTNESS[s] < STRICTNESS[l] for (l, s) in self.moved)

    def report(self) -> str:
        parts = [f"{n} moved from {l} to {s}" for (l, s), n in sorted(self.moved.items())]
        return f"this bundle would have decided {sum(self.moved.values())} of {self.total} " \
               f"calls differently: " + ", ".join(parts) if parts else "no differences"


def shadow(live: Engine, candidate: Engine, recorded: list[tuple[Any, Any, PolicyState]]) -> ShadowDiff:
    """Decide every recorded call with both; enforce neither (section 101.3)."""
    moved, examples = Counter(), defaultdict(list)
    for call, ctx, state in recorded:
        a, b = live.decide(call, ctx, state).kind, candidate.decide(call, ctx, state).kind
        if a != b:
            moved[(a, b)] += 1
            if len(examples[(a, b)]) < 5:
                examples[(a, b)].append(call)
    return ShadowDiff(len(recorded), dict(moved), dict(examples))


def release_needs(diff: ShadowDiff) -> list[str]:
    """Who must approve a bundle: one security reviewer, two for a loosening."""
    return ["security-reviewer"] + (["second-security-reviewer"] if diff.loosening else [])


def unmatched_tools(bundle: Bundle, tools: list[str]) -> list[str]:
    """Tools in a product's scope that no rule names: each must be deliberate."""
    named = set()
    for r in bundle.rules:
        t = r.when.get("tool")
        if isinstance(t, str):
            named.add(t)
        elif isinstance(t, dict):
            named |= set(t.get("in", []))
    return sorted(set(tools) - named)
