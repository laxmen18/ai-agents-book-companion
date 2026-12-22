"""carrow.py: the whole platform, assembled, on fake providers (Chapter 98).

The gateway of Chapter 97, the tool plane of 99, the memory plane of 100 and
the security plane of 101, wired to the kernel: the same objects the planes'
own tests build, joined through the section 96.5.1 interfaces. A scripted
model plays the agent's side, so a run's transitions can be checked one by
one against section 98.7.2's table.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from decimal import Decimal

from agentplatform.gateway import carrow as gw
from agentplatform.gateway.fake import Answer
from agentplatform.kernel.budget import Level, TicketBook, platform_stack
from agentplatform.kernel.kernel import (Deps, Kernel, Planes, Scheduler, Shutdown,
                                         WorkerConfig, worker_loop)
from agentplatform.kernel.runs import RunSpec
from agentplatform.kernel.store import KillSwitch, PlatformStore
from agentplatform.memory.memory import Deps as MemDeps, MemoryService, MemoryStore, Namespace
from agentplatform.memory.plane import MemoryPlaneService
from agentplatform.memory.retrieval import AclService, Corpus, Reranker, RetrievalService
from agentplatform.memory.session import SessionStore
from agentplatform.observe.spans import Tracer
from agentplatform.sdk.config import AgentConfig, BudgetLimits, SubtaskLimits
from agentplatform.security.approvals import ApprovalService, Schedule
from agentplatform.security.audit import AuditLog
from agentplatform.security.broker import Broker, CapabilityService, GrantStore, TokenIssuer
from agentplatform.security.policy import PolicyLibrary, compile_bundle, parse_rules
from agentplatform.tools import carrow as tc
from agentplatform.tools.permissions import Capability

KEY = b"carrow-platform-security"
BOOK_PAGER_FIXED = None      # set by tests from the chapter's own YAML

BASE = "rules:\n  - id: base-default-deny\n    when: {}\n    then: deny\n"

ALLOW_ALL = """base: platform-base@41
rules:
  - id: {p}-reads
    when: {{tool: {{in: [{reads}]}}}}
    then: allow
  - id: {p}-writes
    when: {{tool: {{in: [{writes}]}}}}
    then: {{approve: {{by: "owner:{p}", expires_in: 30m}}}}
"""


def product_bundle(product: str) -> str:
    specs = {s.name: s for s in tc.NAMED}
    names = [r.partition("@")[0] for r in tc.SCOPES[product]]
    reads = [n for n in names if specs[n].effect.klass == "read"] + ["spawn_subtasks"]
    writes = [n for n in names if specs[n].effect.klass != "read"] or ["none.none"]
    return ALLOW_ALL.format(p=product, reads=", ".join(reads), writes=", ".join(writes))


def configs() -> dict[str, AgentConfig]:
    b = lambda steps, usd, wall, day: BudgetLimits(steps, Decimal(str(usd)), wall, Decimal(str(day)))
    return {
        "pager": AgentConfig("pager", "2.4.0", tuple(tc.SCOPES["pager"]), b(60, 4.0, 900, 900),
                             SubtaskLimits(max_fanout=0), "summarise", 600.0,
                             instructions="You are Pager.", claim_class="urgent"),
        "ask": AgentConfig("ask", "3.1.0", tuple(tc.SCOPES["ask"]), b(30, 1.0, 600, 400),
                           SubtaskLimits(max_fanout=0), "answer", None,
                           instructions="You are Ask.", sessions=True, memory=True,
                           claim_class="interactive"),
        "maintainer": AgentConfig("maintainer", "1.9.0", tuple(tc.SCOPES["maintainer"]),
                                  b(200, 12.0, 7200, 1500), SubtaskLimits(), "suspend", None,
                                  instructions="You are Maintainer.", claim_class="standard"),
        "gatekeeper": AgentConfig("gatekeeper", "1.2.0", tuple(tc.SCOPES["gatekeeper"]),
                                  b(20, 2.0, 300, 100), SubtaskLimits(max_fanout=0), "answer",
                                  None, instructions="You are Gatekeeper.",
                                  claim_class="interactive"),
    }


class ConfigStore:
    def __init__(self, cfgs: dict[str, AgentConfig]):
        self.cfgs = cfgs

    def agent(self, name: str) -> AgentConfig:
        return self.cfgs[name]


@dataclass
class Platform:
    kernel: Kernel
    deps: Deps
    store: PlatformStore
    gateway: object
    g: object                         # the gateway's assembly (providers, usage, health)
    tools: object                     # the tool plane's assembly
    approvals: ApprovalService
    audit: AuditLog
    tracer: Tracer
    tickets: TicketBook
    world: dict = field(default_factory=dict)

    async def submit(self, spec: RunSpec):
        return await self.store.create(spec)

    async def drain(self, workers: int = 1, until=None, timeout: float = 10.0) -> None:
        """Run workers until nothing is runnable (or `until()` holds)."""
        self.deps.shutdown = Shutdown()
        tasks = [asyncio_create(worker_loop(WorkerConfig(f"w-{i}", idle_poll_s=0.005),
                                            self.kernel, self.deps)) for i in range(workers)]
        t0 = time.monotonic()
        import asyncio
        while time.monotonic() - t0 < timeout:
            await asyncio.sleep(0.01)
            if until and until():
                break
            if not until and self.store.queued() == 0 and not self._held():
                break
        self.deps.shutdown.set()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _held(self) -> bool:
        return bool(self.store._x("SELECT 1 FROM runs WHERE worker_id IS NOT NULL").fetchone())

    def machine(self, run_id: str) -> str:
        return self.store._x("SELECT machine FROM runs WHERE run_id=?", (run_id,)).fetchone()[0]


def asyncio_create(coro):
    import asyncio
    return asyncio.ensure_future(coro)


def build(*, pager_yaml: str, handlers: dict | None = None, pool: int = 4) -> Platform:
    store = PlatformStore()
    g = gw.build()
    tools = tc.build(handlers)
    tracer = Tracer()
    audit = AuditLog()
    lib = PolicyLibrary(KEY)
    base = parse_rules(BASE)[1]
    lib.load(compile_bundle("pager", "2026.09.14-3", pager_yaml, base, KEY))
    for p in ("ask", "maintainer", "gatekeeper"):
        lib.load(compile_bundle(p, "2026.09.01-1", product_bundle(p), base, KEY))
    caps = CapabilityService()
    broker = Broker(caps, GrantStore(), TokenIssuer())
    tools.pools.exchange = broker.exchange
    approvals = ApprovalService(Schedule({"oncall:checkout-api": "user:dana",
                                          "oncall_secondary:checkout-api": "user:eli"}), audit)
    approvals.listeners.append(lambda run_id, aid, decision: store.wake(run_id))
    tickets = TicketBook()
    g.gateway.budgets = tickets
    sessions = SessionStore()
    corpora = {"runbooks": Corpus("runbooks"), "docs": Corpus("docs")}
    memory = MemoryPlaneService(sessions, MemoryService(MemDeps(
        {"ask": Namespace("ask", "semantic")}, MemoryStore())),
        RetrievalService(corpora, AclService(), Reranker()))
    all_perms = frozenset({"deploys:rollback", "runbooks:execute", "corpus:runbooks:read",
                           "corpus:docs:read", "corpus:postmortems:read",
                           "telemetry:use", "deploys:use", "runbooks:use", "chat:use"})

    def mint(rs, cfg):
        cap = Capability(rs.principal, all_perms, None, rs.depth, time.time() + 900)
        caps.current_caps[rs.run_id] = cap
        return cap
    stacks = {t: platform_stack() for t in set(gw.TENANT.values())}
    planes = Planes(tools=tools.plane, policy=lib, broker=broker, sink=tracer, tickets=tickets,
                    stacks=stacks, mint=mint, model_window=200_000)
    sched = Scheduler(pool)
    kernel = Kernel(store, g.gateway, tools.plane, memory, lib, broker, approvals, tracer,
                    ConfigStore(configs()))
    deps = Deps(store=store, scheduler=sched, killswitch=KillSwitch(store),
                configs=ConfigStore(configs()), planes=planes)
    return Platform(kernel, deps, store, g.gateway, g, tools, approvals, audit, tracer, tickets)


def model_script(g, *turns: Answer, model: str = "a-large-2026-06-01") -> None:
    """What the model will say, in order."""
    g.providers.script(model, *turns)


def call(i: str, name: str, **args) -> tuple:
    return (i, name, args)
