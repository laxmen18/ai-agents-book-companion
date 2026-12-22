"""broker.py: the credential broker (section 101.2).

A run never holds a secret. The broker grants a handle, scoped to one
principal, one tool and one run, for a short time; the sandbox's supervisor
exchanges the handle for a configured client, once, over a channel only it
can reach. Every grant and every exchange is recorded. Chapter 101's
listing extends this module; what is here is what the tool plane needs.
"""
from __future__ import annotations

import dataclasses
import secrets
import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CredentialGrant:
    handle: str                       # opaque; useless outside the sandbox's channel
    expires_at: float
    principal: str = ""
    tool: str = ""
    run_id: str = ""
    scopes: tuple[str, ...] = ()


@dataclass
class Client:
    """What a handler receives: a client already configured for a system.
    It can make calls; it cannot show its credential."""
    system: str
    scopes: tuple[str, ...]
    principal: str
    _secret: str = field(repr=False, default="")

    def __repr__(self):
        return f"Client({self.system}, scopes={self.scopes}, for={self.principal})"

    def auth_header(self) -> str:
        return "Bearer [held by the client]"


class GrantError(Exception):
    pass


class SimpleBroker:
    """Grant and exchange, with the rules that matter: a handle is single-use,
    expires, and is bound to its run and tool."""

    def __init__(self, vault: dict[str, str] | None = None, clock=time.time):
        self.vault = dict(vault or {})            # system -> secret; never leaves this object
        self.clock = clock
        self.grants: dict[str, CredentialGrant] = {}
        self.used: set[str] = set()
        self.log: list[tuple[str, str, str, str]] = []    # (op, run, tool, principal)

    async def grant(self, principal: str, tool, run_id: str, ttl_s: int) -> CredentialGrant:
        scopes = tuple(s for need in tool.credentials for s in need.scopes)
        g = CredentialGrant(handle="gh_" + secrets.token_urlsafe(18), principal=principal,
                            tool=tool.name, run_id=run_id, scopes=scopes,
                            expires_at=self.clock() + ttl_s)
        self.grants[g.handle] = g
        self.log.append(("grant", run_id, tool.name, principal))
        return g

    async def exchange(self, handle: str, attestation=None) -> Client | None:
        g = self.grants.get(handle)
        if g is None or handle in self.used:
            raise GrantError("unknown or already used grant handle")
        if self.clock() > g.expires_at:
            raise GrantError("grant expired")
        self.used.add(handle)
        self.log.append(("exchange", g.run_id, g.tool, g.principal))
        system = g.tool.split(".")[0]
        return Client(system, g.scopes, g.principal, self.vault.get(system, ""))


# -- section 101.2: the platform broker ---------------------------------------------------
class NotAuthorized(Exception):
    pass


class InvalidGrant(Exception):
    pass


def now() -> float:
    return time.time()


@dataclass(frozen=True)
class SandboxAttestation:
    """The sandbox runtime's signed statement of which image and run a
    sandbox holds. Here the runtime (`Box`) constructs it; nothing inside a
    handler can."""
    image_digest: str
    run_id: str


@dataclass
class GrantRecord:
    principal: str
    run_id: str
    tool: str
    tool_version: str
    needs: tuple
    audience: str
    expires_at: float
    redeemed: bool

    def remaining_s(self) -> float:
        return max(0.0, self.expires_at - now())


class GrantStore:
    def __init__(self):
        self._d: dict[str, GrantRecord] = {}
        self.lock = __import__("threading").Lock()

    async def put(self, handle: str, rec: GrantRecord) -> None:
        self._d[handle] = rec

    async def take(self, handle: str) -> GrantRecord | None:
        """Atomic: the first caller gets the record (marked redeemed after),
        every later caller gets it already redeemed."""
        with self.lock:
            rec = self._d.get(handle)
            if rec is None:
                return None
            first = dataclasses.replace(rec)
            rec.redeemed = True
            return first

    def for_run(self, run_id: str) -> list[GrantRecord]:
        return [g for g in self._d.values() if g.run_id == run_id]


@dataclass(frozen=True)
class Token:
    system: str
    subject: str
    actor: str                         # RFC 8693's act claim: the run, not the user
    scopes: tuple[str, ...]
    expires_at: float
    secret: str = dataclasses.field(repr=False, default="")


@dataclass(frozen=True)
class Credentials:
    tokens: tuple[Token, ...]

    def client(self, system: str) -> Client:
        t = next(t for t in self.tokens if t.system == system)
        return Client(system, t.scopes, t.subject, t.secret)


class TokenIssuer:
    """Mints short-lived tokens through token exchange where a system supports
    it; for vendors that accept only long-lived keys it mints a proxy
    credential, and the egress proxy attaches the real key (101.5)."""

    def __init__(self, vault: dict[str, str] | None = None, *, proxy_only: set[str] = frozenset()):
        self._vault = dict(vault or {})
        self.proxy_only = set(proxy_only)
        self.minted: list[Token] = []
        self.revoked: set[str] = set()

    async def mint_all(self, *, subject: str, actor: str, needs, ttl_s: float) -> Credentials:
        out = []
        for n in needs:
            secret = ("proxy:" + secrets.token_urlsafe(12)) if n.system in self.proxy_only \
                else "tok_" + secrets.token_urlsafe(16)
            out.append(Token(n.system, subject, actor, tuple(n.scopes), now() + ttl_s, secret))
        self.minted += out
        return Credentials(tuple(out))

    def revoke_run(self, run_id: str) -> int:
        n = 0
        for t in self.minted:
            if t.actor == f"run:{run_id}" and t.secret not in self.revoked:
                self.revoked.add(t.secret)
                n += 1
        return n


class CapabilityService:
    """The run's current capability, re-derived (section 99.4): the broker
    checks it at grant time, not the one the run started with."""

    def __init__(self):
        self.current_caps: dict[str, object] = {}

    async def current(self, run_id: str):
        cap = self.current_caps.get(run_id)
        if cap is None:
            raise NotAuthorized(f"run {run_id} has no capability")
        return cap


class Broker:
    def __init__(self, capabilities: CapabilityService, grants: GrantStore,
                 issuer: TokenIssuer):
        self.capabilities, self.grants, self.issuer = capabilities, grants, issuer

    async def grant(self, principal: str, tool: ToolSpec, run_id: str,
                    ttl_s: int) -> CredentialGrant:
        """Called by the kernel. Returns a handle, never a secret."""
        cap = await self.capabilities.current(run_id)            # §99.4, re-checked
        needs = tool.credentials                                  # declared (§99.1)
        if not all(cap.permits(n.permission) for n in needs):
            raise NotAuthorized(tool.name)
        handle = secrets.token_urlsafe(32)
        await self.grants.put(handle, GrantRecord(
            principal=principal, run_id=run_id, tool=tool.name,
            tool_version=tool.version, needs=needs,
            audience=tool.image,                 # only this image may redeem it
            expires_at=now() + ttl_s, redeemed=False))
        return CredentialGrant(handle=handle, expires_at=now() + ttl_s)

    async def redeem(self, handle: str, attestation: SandboxAttestation) -> Credentials:
        """Called by the supervisor inside the sandbox, once."""
        g = await self.grants.take(handle)                       # atomic; single use
        if g is None or g.redeemed or g.expires_at < now():
            raise InvalidGrant()
        if attestation.image_digest != g.audience or attestation.run_id != g.run_id:
            raise InvalidGrant()                                  # wrong sandbox
        return await self.issuer.mint_all(
            subject=g.principal, actor=f"run:{g.run_id}", needs=g.needs,
            ttl_s=min(300, g.remaining_s()))

    async def exchange(self, handle: str, attestation: SandboxAttestation) -> Client:
        """The supervisor's view: redeem, then hand the handler a configured
        client for the tool's first system (never the token itself)."""
        creds = await self.redeem(handle, attestation)
        return creds.client(creds.tokens[0].system) if creds.tokens else None

    def end_of_run(self, run_id: str) -> int:
        """Revocation at run end (section 101.2)."""
        return self.issuer.revoke_run(run_id)
