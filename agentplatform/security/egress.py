"""egress.py: the one door out, with the defenses of section 101.5.

Extends the tool plane's proxy with what the security plane adds: the proxy,
not the sandbox, resolves each host; internal, link-local, loopback and
metadata addresses are refused unless the tool declares that internal host;
redirects are re-checked; the address is pinned for the connection, so a
name cannot resolve to an allowed address for the check and a forbidden one
for the request; outbound bodies far larger than declared are refused; and
vendor keys are attached here, for that vendor's host only.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any, Callable

from agentplatform.tools.sandbox import EgressPolicy, EgressProxy, SandboxViolation

METADATA = {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("fd00:ec2::254")}


def internal(addr: str) -> bool:
    ip = ipaddress.ip_address(addr)
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved \
        or ip in METADATA or ip.is_unspecified


@dataclass
class SecureEgressProxy(EgressProxy):
    resolver: Callable[[str], str] = None              # host -> address, at the proxy
    declared_internal: dict[str, set[str]] = field(default_factory=dict)   # tool -> hosts
    max_body: dict[str, int] = field(default_factory=dict)                 # tool -> bytes
    vendor_keys: dict[str, str] = field(default_factory=dict)              # host -> key
    pinned: dict[tuple[str, str], str] = field(default_factory=dict)      # (run, host) -> addr
    alerts: list[str] = field(default_factory=list)
    sent: list[tuple[str, str, dict]] = field(default_factory=list)       # (host, addr, headers)

    def __post_init__(self):
        super().__init__(self._upstream)
        self.responses: dict[tuple[str, str], Any] = {}       # (host, path) -> response

    async def _upstream(self, method, host, path, body):
        return self.responses.get((host, path), {"status": 200, "host": host, "path": path})

    def _refuse(self, policy: EgressPolicy, method: str, host: str, why: str):
        self.log.append((policy.tool, policy.run_id, method, host, False))
        raise SandboxViolation(f"egress refused: {why}")

    async def request(self, policy: EgressPolicy, method: str, host: str, path: str = "/",
                      body: Any = None, _hops: int = 0) -> Any:
        method = method.upper()
        if host not in policy.hosts:
            return self._refuse(policy, method, host, f"{host} not declared by {policy.tool}")
        if policy.safe_methods_only and method not in ("GET", "HEAD", "OPTIONS"):
            return self._refuse(policy, method, host, f"{method} from a read-only tool")
        size = len(str(body or "").encode())
        if size > self.max_body.get(policy.tool, 64 * 1024):
            self.alerts.append(f"{policy.tool} sent {size} bytes to {host}")
            return self._refuse(policy, method, host, "outbound body larger than declared")
        key = (policy.run_id, host)
        addr = self.pinned.get(key) or self.resolver(host)        # resolved here, once
        self.pinned[key] = addr
        if internal(addr) and host not in self.declared_internal.get(policy.tool, set()):
            return self._refuse(policy, method, host, f"{host} resolves to internal {addr}")
        headers = {}
        if host in self.vendor_keys:
            headers["authorization"] = "key attached at the proxy"
        self.sent.append((host, addr, headers))
        self.log.append((policy.tool, policy.run_id, method, host, True))
        resp = await self.upstream(method, host, path, body)
        if isinstance(resp, dict) and resp.get("status") in (301, 302, 307, 308) and _hops < 3:
            target = resp["location"]                              # re-checked, every hop
            return await self.request(policy, method, target, "/", body, _hops + 1)
        return resp
