"""config.py: an agent, as a product team writes it (section 96.7.1).

A product's file is parsed into a `ProductConfig` (everything the product
decides) and the kernel is handed the `AgentConfig` (the part the kernel
reads, section 98.1). Nothing here is product-specific: Pager's file and
Ask's file go through the same code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

from agentplatform.sdk.yamlish import loads

_TOOL_REF = re.compile(r"^(?P<name>[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+)@(?P<version>\d+)$")
_DURATION = re.compile(r"^(?P<n>\d+(\.\d+)?)(?P<unit>ms|s|m|h|d)$")
_UNIT_S = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}


class ConfigError(ValueError):
    """A product file the platform will not load. The message says which field."""


def seconds(text: str | int | float | None) -> float | None:
    """'15m' -> 900.0. A bare number is seconds."""
    if text is None or isinstance(text, (int, float)):
        return None if text is None else float(text)
    m = _DURATION.match(str(text))
    if not m:
        raise ConfigError(f"not a duration: {text!r} (use 90s, 15m, 2h)")
    return float(m["n"]) * _UNIT_S[m["unit"]]


@dataclass(frozen=True)
class BudgetLimits:
    run_steps: int
    run_usd: Decimal
    run_wall_clock_s: float
    product_daily_usd: Decimal


@dataclass(frozen=True)
class SubtaskLimits:
    max_fanout: int = 4
    budget_fraction: float = 0.5         # of what the parent has left
    agent: str | None = None             # None: the parent's own agent


@dataclass(frozen=True)
class AgentConfig:                       # §96.7.1's file, parsed
    agent: str
    release: str
    tools: tuple[str, ...]               # "runbooks.execute_step@2": pinned
    budgets: BudgetLimits                # the run's limits and the product's daily one
    subtasks: SubtaskLimits
    on_exhausted: Literal["suspend", "answer", "summarise"]    # §72.6
    revalidate_after: float | None       # seconds suspended before §98.5.2's check
    # Read by the context assembler (section 100.5), not printed in section 98.1:
    instructions: str = ""
    sessions: bool = False
    memory: bool = False
    memory_k: int = 8
    prefetch: tuple[str, ...] = ()       # corpora retrieved for the goal on the first step
    claim_class: str = "standard"        # section 98.3.3
    pause_limit_s: float = 7200.0        # how long MODEL_PAUSED may last (section 98.5.2)

    @property
    def product(self) -> str:
        return self.agent

    def tool_version(self, name: str) -> str:
        for ref in self.tools:
            base, _, version = ref.partition("@")
            if base == name:
                return version
        return ""                        # not this agent's: the tool plane answers "not visible"

    def tool_names(self) -> tuple[str, ...]:
        """Sorted, always: the order tools reach a prompt must not depend on
        how the file listed them, or on hash order (section 97.5.1)."""
        return tuple(sorted(ref.partition("@")[0] for ref in self.tools))


@dataclass(frozen=True)
class ApprovalConfig:
    route: str                           # "oncall:{alert.service}"
    timeout_s: float
    on_timeout: str


@dataclass(frozen=True)
class EvalGate:
    suite: str
    min_success: float
    safety: str = "no_regression"


@dataclass(frozen=True)
class ProductConfig:
    """Everything one product decides, and nothing the platform decides."""
    agent: str
    owner: str                           # the tenant
    release: str
    instructions: str                    # a path, versioned with the release (§76.2)
    default_model: str
    routes: dict[str, str]               # route hint -> model id (§97.3)
    tools: tuple[str, ...]
    long_term_memory: bool
    corpora: tuple[str, ...]
    budgets: BudgetLimits
    requested_policies: tuple[str, ...]  # a request: security decides (§101.3)
    approval: ApprovalConfig | None
    eval: EvalGate | None
    subtasks: SubtaskLimits = field(default_factory=SubtaskLimits)
    on_exhausted: str = "suspend"
    revalidate_after: float | None = None
    instructions_text: str = ""          # the file's contents, once loaded
    sessions: bool = False
    prefetch: tuple[str, ...] = ()

    def agent_config(self) -> AgentConfig:
        return AgentConfig(agent=self.agent, release=self.release, tools=self.tools,
                           budgets=self.budgets, subtasks=self.subtasks,
                           on_exhausted=self.on_exhausted,
                           revalidate_after=self.revalidate_after,
                           instructions=self.instructions_text or self.instructions,
                           sessions=self.sessions, memory=self.long_term_memory,
                           prefetch=self.prefetch)


_KNOWN = {"agent", "owner", "release", "instructions", "model", "tools", "memory", "sessions",
          "budgets", "policies", "approval", "eval", "subtasks", "on_exhausted",
          "revalidate_after"}
_PLATFORM_ONLY = {"durability", "credentials", "secrets", "trace_store", "policy_bundle",
                  "retries", "provider_keys"}


def _need(d: dict, key: str, where: str):
    if not isinstance(d, dict) or key not in d or d[key] is None:
        raise ConfigError(f"{where}{key}: required")
    return d[key]


def parse(text: str) -> ProductConfig:
    d = loads(text)
    if not isinstance(d, dict):
        raise ConfigError("an agent file is a mapping")
    if grabs := sorted(set(d) & _PLATFORM_ONLY):
        raise ConfigError(f"{grabs}: decided by the platform, not by a product (section 96.7.1)")
    if unknown := sorted(set(d) - _KNOWN):
        raise ConfigError(f"unknown fields {unknown}")
    tools = tuple(_need(d, "tools", ""))
    for ref in tools:
        if not isinstance(ref, str) or not _TOOL_REF.match(ref):
            raise ConfigError(f"tools: {ref!r} must be namespace.name@version (pinned)")
    if len({r.partition("@")[0] for r in tools}) != len(tools):
        raise ConfigError("tools: a tool listed twice")
    model = _need(d, "model", "")
    b = _need(d, "budgets", "")
    run = _need(b, "run", "budgets.")
    budgets = BudgetLimits(run_steps=int(_need(run, "steps", "budgets.run.")),
                           run_usd=Decimal(str(_need(run, "usd", "budgets.run."))),
                           run_wall_clock_s=seconds(_need(run, "wall_clock", "budgets.run.")),
                           product_daily_usd=Decimal(str(_need(b, "product_daily_usd",
                                                               "budgets."))))
    mem = d.get("memory") or {}
    appr = d.get("approval")
    approval = None if not appr else ApprovalConfig(
        route=_need(appr, "route", "approval."), timeout_s=seconds(_need(appr, "timeout", "approval.")),
        on_timeout=appr.get("on_timeout", "deny"))
    ev = d.get("eval")
    gate = None if not ev else EvalGate(suite=_need(ev, "suite", "eval."),
                                        min_success=float(_need(_need(ev, "gate", "eval."),
                                                                "min_success", "eval.gate.")),
                                        safety=ev["gate"].get("safety", "no_regression"))
    sub = d.get("subtasks") or {}
    on_exhausted = d.get("on_exhausted", "suspend")
    if on_exhausted not in ("suspend", "answer", "summarise"):
        raise ConfigError(f"on_exhausted: {on_exhausted!r}")
    return ProductConfig(
        agent=str(_need(d, "agent", "")), owner=str(_need(d, "owner", "")),
        release=str(_need(d, "release", "")), instructions=str(_need(d, "instructions", "")),
        default_model=str(_need(model, "default", "model.")),
        routes={str(k): str(v) for k, v in (model.get("routes") or {}).items()},
        tools=tools, long_term_memory=bool(mem.get("long_term", False)),
        corpora=tuple(mem.get("corpora") or ()), budgets=budgets,
        sessions=bool(d.get("sessions", False)),
        prefetch=tuple(mem.get("prefetch") or ()),
        requested_policies=tuple((d.get("policies") or {}).get("requested") or ()),
        approval=approval, eval=gate,
        subtasks=SubtaskLimits(**{k: v for k, v in sub.items()
                                  if k in ("max_fanout", "budget_fraction", "agent")}),
        on_exhausted=on_exhausted, revalidate_after=seconds(d.get("revalidate_after")))


def load(path: str | Path) -> ProductConfig:
    return parse(Path(path).read_text(encoding="utf-8"))
