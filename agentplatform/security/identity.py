"""identity.py: who a run acts as, and how that travels (section 101.1).

The principal is accepted from exactly one place, the edge's authentication,
and carried signed everywhere else. A person's principal comes from their
single-sign-on session; a service's from its workload identity; a product
backend asking on behalf of a user must present that user's own session
token. The run API then issues a run token, a signed statement of (run,
principal, product, tenant), and every plane takes the principal from it.

Signatures here are HMAC-SHA256 with a key only the run API holds; the
production platform signs with an asymmetric key so that planes hold only
the public half (the standard library has no asymmetric signatures).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass


class AuthError(Exception):
    pass


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Signer:
    def __init__(self, key: bytes | None = None):
        self._key = key or secrets.token_bytes(32)

    def sign(self, claims: dict) -> str:
        body = _b64(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def verify(self, token: str) -> dict:
        try:
            body, sig = token.split(".")
        except ValueError:
            raise AuthError("malformed token") from None
        want = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(want, sig):
            raise AuthError("bad signature")
        return json.loads(_unb64(body))


@dataclass(frozen=True)
class RunClaims:
    run_id: str
    principal: str
    product: str
    tenant: str
    expires_at: float


class Edge:
    """Authentication where requests enter (the run API, section 103.1)."""

    def __init__(self, clock=time.time):
        self.sso = Signer()                 # the company login's session tokens
        self.workload = Signer()            # service identities
        self.webhooks: dict[str, Signer] = {}
        self.clock = clock

    def login(self, user: str, ttl_s: float = 8 * 3600) -> str:
        return self.sso.sign({"sub": f"user:{user}", "exp": self.clock() + ttl_s})

    def service_token(self, service: str) -> str:
        return self.workload.sign({"sub": f"svc:{service}", "exp": self.clock() + 3600})

    def principal_from(self, *, session: str | None = None, workload: str | None = None,
                       on_behalf_session: str | None = None,
                       webhook: tuple[str, str, dict] | None = None,
                       body: dict | None = None) -> str:
        """Never from a field in the request body. A webhook's subject counts
        only when its sender's signature over it verifies (section 101.1.1)."""
        if body and ("principal" in body or "user" in body) and not (session or webhook):
            raise AuthError("a principal in the request body is not accepted")
        if session:
            return self._check(self.sso, session)
        if workload:
            caller = self._check(self.workload, workload)
            if on_behalf_session:                       # a backend asking for a user
                return self._check(self.sso, on_behalf_session)
            if webhook:
                sender, token, _ = webhook
                claims = self.webhooks[sender].verify(token)
                return claims["requester"]
            return caller
        raise AuthError("unauthenticated")

    def _check(self, signer: Signer, token: str) -> str:
        c = signer.verify(token)
        if c["exp"] < self.clock():
            raise AuthError("session expired")
        return c["sub"]


class RunTokens:
    """Issued by the run API at creation; verified by every plane."""

    def __init__(self, clock=time.time, key: bytes | None = None):
        self._signer, self.clock = Signer(key), clock

    def issue(self, run_id: str, principal: str, product: str, tenant: str,
              ttl_s: float = 86400) -> str:
        return self._signer.sign({"run": run_id, "sub": principal, "product": product,
                                  "tenant": tenant, "exp": self.clock() + ttl_s})

    def verify(self, token: str) -> RunClaims:
        c = self._signer.verify(token)
        if c["exp"] < self.clock():
            raise AuthError("run token expired")
        return RunClaims(c["run"], c["sub"], c["product"], c["tenant"], c["exp"])

    def check(self, token: str, ctx) -> RunClaims:
        """At a plane boundary: the CallContext must agree with the signed token."""
        claims = self.verify(token)
        for field_, want in (("run_id", claims.run_id), ("principal", claims.principal),
                             ("product", claims.product), ("tenant", claims.tenant)):
            if getattr(ctx, field_) != want:
                raise AuthError(f"CallContext.{field_} does not match the run token")
        return claims
