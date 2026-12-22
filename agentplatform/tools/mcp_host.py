"""mcp_host.py: third-party MCP servers, run as ordinary tools (section 99.5).

The kernel and the agents never speak MCP. The host connects to each server,
lists its tools, and registers the ones the onboarding team chose as
ordinary `ToolSpec`s, with the platform's fields (effect, permissions,
egress, sandbox, owner) declared by that team, never by the server. Names,
descriptions and schemas are hashed and frozen at review; on every
reconnection the host compares, and a difference reaches no agent: it opens
a review task. Sampling is refused; elicitation becomes an approval-inbox item.

A server here is any object with `list_tools()` and `call_tool(name, args)`,
plus the revision it speaks (`protocol`): the host speaks both 2025-11-25
and 2026-07-28 and asks each server once which it is (section 99.5).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentplatform.tools.spec import (CostModel, CredentialNeed, DeclaredEffect, SandboxProfile,
                                      ToolSpec)

REVISIONS = ("2025-11-25", "2026-07-28")


class McpServer(Protocol):
    protocol: str

    def list_tools(self) -> list[dict]: ...
    async def call_tool(self, name: str, arguments: dict) -> Any: ...


@dataclass(frozen=True)
class Declaration:
    """What the onboarding team declares for one tool (section 99.5.1, step 4)."""
    effect: str
    permissions: frozenset[str]
    egress: frozenset[str]
    owner: str
    sandbox: str = "light"
    idempotency: str = "none"
    credentials: tuple[CredentialNeed, ...] = ()
    max_duration_s: int = 30


@dataclass
class ReviewTask:
    server: str
    tool: str
    change: str                       # "new", "changed", "removed"


@dataclass
class Onboarded:
    server: str
    vendor: str
    image: str
    declarations: dict[str, Declaration]           # only the tools the products need
    frozen: dict[str, str] = field(default_factory=dict)   # tool -> hash at review
    excluded: set[str] = field(default_factory=set)        # listed, deliberately not registered
    revision: str = ""


def _hash(tool: dict) -> str:
    return hashlib.sha256(json.dumps([tool.get("name"), tool.get("description"),
                                      tool.get("inputSchema"), tool.get("outputSchema")],
                                     sort_keys=True).encode()).hexdigest()


class McpHost:
    def __init__(self, lifecycle):
        self.lifecycle = lifecycle
        self.servers: dict[str, tuple[McpServer, Onboarded]] = {}
        self.reviews: list[ReviewTask] = []
        self.inbox: list[dict] = []                 # elicitations, for the approval inbox

    def negotiate(self, server: McpServer) -> str:
        rev = getattr(server, "protocol", REVISIONS[0])
        if rev not in REVISIONS:
            raise ValueError(f"unsupported MCP revision {rev}")
        if getattr(server, "requires_sampling", False):
            raise PermissionError("servers that require sampling are not onboarded")
        return rev

    def onboard(self, server: McpServer, o: Onboarded, *, version: str = "1.0.0") -> list[ToolSpec]:
        """Steps 3 to 7: register only the declared tools, freeze what was
        reviewed, refuse sampling. Returns the specs, in `dev` status; they
        are promoted like any other tool."""
        o.revision = self.negotiate(server)
        listed = {t["name"]: t for t in server.list_tools()}
        o.excluded = set(listed) - set(o.declarations)       # step 3: not needed, not registered
        specs = []
        for name, d in sorted(o.declarations.items()):
            if name not in listed:
                raise KeyError(f"{o.server} does not offer {name}")
            t = listed[name]
            o.frozen[name] = _hash(t)
            spec = ToolSpec(
                name=f"{o.server}.{name}", version=version,
                description=t.get("description", ""),
                input_schema=t.get("inputSchema") or {"type": "object"},
                output_schema=t.get("outputSchema") or {},
                effect=DeclaredEffect(klass=d.effect), permissions=d.permissions,
                cost=CostModel(), max_duration_s=d.max_duration_s, cancellable=False,
                compensation=None, sandbox=SandboxProfile(d.sandbox), egress=d.egress,
                credentials=d.credentials, idempotency=d.idempotency, owner=d.owner,
                status="dev", image=o.image, review=None)
            specs.append(self.lifecycle.register(spec))
        self.servers[o.server] = (server, o)
        return specs

    def reconnect(self, server_name: str) -> list[ReviewTask]:
        """Compare the server's tools with what was frozen at review. Anything
        new or changed opens a review task and changes nothing agents see."""
        server, o = self.servers[server_name]
        o.revision = self.negotiate(server)
        listed = {t["name"]: t for t in server.list_tools()}
        found = []
        for name, h in o.frozen.items():
            if name not in listed:
                found.append(ReviewTask(server_name, name, "removed"))
            elif _hash(listed[name]) != h:
                found.append(ReviewTask(server_name, name, "changed"))
        for name in sorted(set(listed) - set(o.frozen) - o.excluded):
            found.append(ReviewTask(server_name, name, "new"))
        self.reviews += found
        return found

    def exposed(self, server_name: str) -> set[str]:
        """The tools agents may be shown: frozen, and unchanged since."""
        held = {r.tool for r in self.reviews if r.server == server_name}
        _, o = self.servers[server_name]
        return {f"{server_name}.{n}" for n in o.frozen if n not in held}

    async def call(self, tool: str, arguments: dict) -> Any:
        server_name, _, name = tool.partition(".")
        if tool not in self.exposed(server_name):
            raise PermissionError(f"{tool} is held for review")
        server, _ = self.servers[server_name]
        result = await server.call_tool(name, arguments)
        if isinstance(result, dict) and result.get("type") == "sampling":
            raise PermissionError("sampling requests are refused (section 99.5)")
        if isinstance(result, dict) and result.get("type") in ("elicitation", "input_required"):
            self.inbox.append({"tool": tool, "asks": result.get("message", "")})
            return {"status": "waiting_for_a_person",
                    "note": "the request was sent to the approval inbox"}
        return result

    def handler(self, tool: str):
        """A sandbox handler that calls the server: what the image runs."""
        async def run(args, env):
            return await self.call(tool, args)
        return run
