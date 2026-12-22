"""carrow.py: Carrow's tool plane, assembled (Chapter 99).

A registry with the products' scopes at the sizes of section 99.2 (Pager 23,
Ask 31, Maintainer 58 with a core set of 8, Gatekeeper 14), handlers for the
tools the tests and the platform's end-to-end runs call, and the plane wired
to a broker, pools, a proxy and blob storage. The many tools no test calls
are registered with a generic handler, as low-volume tools are.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from agentplatform.observe.spans import Tracer
from agentplatform.security.broker import SimpleBroker
from agentplatform.tools.executor import Blobs, Executor
from agentplatform.tools.plane import ToolPlaneService
from agentplatform.tools.registry import Lifecycle, Registry, RegistryStore, ToolIndex, Trial, TTLCache
from agentplatform.tools.sandbox import EgressProxy, Images, Pools
from agentplatform.tools.spec import (CostModel, CredentialNeed, DeclaredEffect, SandboxProfile,
                                      ToolSpec)

OBJ = {"type": "object"}


def spec(name: str, description: str, *, effect: str = "read", version: str = "1.0.0",
         params: dict | None = None, required=(), perms=(), egress=("api.internal",),
         idempotency: str = "natural", compensation: str | None = None, heavy: bool = False,
         max_s: int = 30, resource_args=None, cancellable: bool = False) -> ToolSpec:
    system = name.split(".")[0]
    return ToolSpec(
        name=name, version=version, description=description,
        input_schema={"type": "object", "properties": params or {}, "required": list(required),
                      "additionalProperties": False},
        output_schema=OBJ, effect=DeclaredEffect(klass=effect, resource_args=resource_args),
        permissions=frozenset(perms), cost=CostModel(), max_duration_s=max_s,
        cancellable=cancellable, compensation=compensation,
        sandbox=SandboxProfile("heavy" if heavy else "light"), egress=frozenset(egress),
        credentials=(CredentialNeed(system, (f"{system}:{effect}",)),),
        idempotency=idempotency, owner=f"team-{system}", status="dev",
        image="sha256:" + hashlib.sha256(f"{name}@{version}".encode()).hexdigest()[:16],
        review=None)


S = {"type": "string"}
N = {"type": "integer"}

NAMED = [
    spec("telemetry.query_metrics", "Query a metric for a service over a time window. "
         "Returns points and a summary.", version="3.0.0",
         params={"service": S, "metric": S, "window": {"type": "string", "enum":
                 ["15m", "1h", "6h", "24h"]}}, required=("service", "metric", "window")),
    spec("telemetry.search_logs", "Search a service's logs for a pattern in a time window.",
         version="2.0.0", params={"service": S, "pattern": S}, required=("service", "pattern")),
    spec("deploys.list_recent", "List the recent deploys of a service with times and authors.",
         params={"service": S}, required=("service",)),
    spec("deploys.rollback", "Roll a service back to its previous deploy. Changes production.",
         effect="destructive", params={"service": S}, required=("service",),
         idempotency="keyed", perms=("deploys:rollback",), resource_args=("service",),
         egress=("deploy.internal",)),
    spec("runbooks.search", "Search the runbooks for steps that handle a symptom.",
         params={"query": S}, required=("query",), perms=("corpus:runbooks:read",)),
    spec("runbooks.execute_step", "Run one approved step of a runbook against a service.",
         effect="write", version="2.0.0", params={"runbook": S, "step": N, "service": S},
         required=("runbook", "step", "service"), idempotency="keyed",
         perms=("runbooks:execute",), resource_args=("service",)),
    spec("chat.post_incident_summary", "Post a summary to the incident's channel.",
         effect="write", params={"channel": S, "text": S}, required=("channel", "text"),
         idempotency="keyed", resource_args=("channel",), egress=("chat.internal",)),
    spec("docs.search", "Search engineering documentation for passages about a question.",
         params={"query": S}, required=("query",), perms=("corpus:docs:read",)),
    spec("postmortems.search", "Search incident postmortems; restricted to SRE readers.",
         params={"query": S}, required=("query",), perms=("corpus:postmortems:read",)),
    spec("code.read_file", "Read a file from the repository at a revision.",
         params={"path": S}, required=("path",)),
    spec("code.search", "Search the code for a symbol or text across the repository.",
         params={"query": S}, required=("query",)),
    spec("tests.run", "Run the test suite or a subset in a fresh sandbox.", heavy=True,
         max_s=600, params={"target": S}, required=("target",)),
    spec("code.apply_patch", "Apply a patch to the working copy.", effect="write",
         params={"patch": S}, required=("patch",), idempotency="keyed"),
    spec("access.review_request", "Read an access-change request and its requester.",
         params={"request": S}, required=("request",)),
]

FILLER = {   # (product, prefix, count): the many tools no test calls
    "pager": ("ops", 23 - 7),
    "ask": ("kb", 31 - 4),
    "maintainer": ("repo", 58 - 4),
    "gatekeeper": ("iam", 14 - 1),
}

SCOPES = {
    "pager": ["telemetry.query_metrics@3", "telemetry.search_logs@2", "deploys.list_recent@1",
              "deploys.rollback@1", "runbooks.search@1", "runbooks.execute_step@2",
              "chat.post_incident_summary@1"],
    "ask": ["docs.search@1", "postmortems.search@1", "runbooks.search@1", "code.search@1"],
    "maintainer": ["code.read_file@1", "code.search@1", "tests.run@1", "code.apply_patch@1"],
    "gatekeeper": ["access.review_request@1"],
}

CORE = {"maintainer": {"code.read_file", "code.search", "tests.run", "code.apply_patch",
                       "repo.tool_00", "repo.tool_01", "repo.tool_02", "repo.tool_03"}}

VERBS = ["list", "describe", "lint", "format", "audit", "inspect", "summarize", "diff",
         "annotate", "tag", "label", "count", "graph", "trace", "profile", "bench"]
NOUNS = ["branches", "commits", "issues", "builds", "artifacts", "owners", "dependencies",
         "licenses", "coverage", "flakes", "migrations", "configs", "secrets_scan", "schemas"]


def filler(prefix: str, n: int) -> list[ToolSpec]:
    out = []
    for i in range(n):
        v, o = VERBS[i % len(VERBS)], NOUNS[(i * 5) % len(NOUNS)]
        out.append(spec(f"{prefix}.tool_{i:02d}", f"{v.title()} {o.replace('_', ' ')} for a "
                        f"project and report what was found.", params={"project": S}))
    return out


@dataclass
class Assembled:
    plane: ToolPlaneService
    registry: Registry
    lifecycle: Lifecycle
    broker: SimpleBroker
    proxy: EgressProxy
    pools: Pools
    images: Images
    blobs: Blobs
    tracer: Tracer


async def _generic(args, env):
    return {"ok": True, "args": args}


def build(handlers: dict | None = None) -> Assembled:
    store, images, proxy, blobs, tracer = RegistryStore(), Images(), EgressProxy(), Blobs(), Tracer()
    registry = Registry(store, TTLCache(), ToolIndex())
    life = Lifecycle(registry)
    broker = SimpleBroker({"telemetry": "tok-telemetry", "deploys": "tok-deploys"})
    pools = Pools(images, proxy, broker.exchange)
    plane = ToolPlaneService(registry, Executor(registry, pools, proxy, blobs, tracer))
    trial = Trial(contract_tests_passed=True, requests=())
    for product, refs in SCOPES.items():
        prefix, n = FILLER[product]
        names = list(refs) + [f"{t.name}@1" for t in filler(prefix, n)]
        life.scope(product, tuple(names), core=CORE.get(product, set()),
                   max_visible=24)
    for t in NAMED + [t for p, (prefix, n) in FILLER.items() for t in filler(prefix, n)]:
        if (t.name, t.version) in store.specs:
            continue
        life.register(t)
        life.promote(t.name, t.version, trial, reviewed_by="platform-review", on_call=t.owner)
        images.deploy(t.image, (handlers or {}).get(t.name, _generic))
    return Assembled(plane, registry, life, broker, proxy, pools, images, blobs, tracer)
