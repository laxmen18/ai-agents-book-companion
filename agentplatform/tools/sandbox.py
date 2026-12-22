"""sandbox.py: sandboxes, warm pools and the egress proxy (section 99.3).

A model of the executor's environment, not an isolation boundary: the real
platform runs gVisor containers and microVMs (Chapter 64), which this
repository cannot. What is modelled is every rule the tool plane relies
on, so that the executor's code can be tested against it: a sandbox serves
one call and is destroyed; a handler gets a configured client, never a
secret; its only way out is the proxy, which allows the declared hosts and,
for read-only tools, safe methods only; it sees no host files and no other
sandbox. Each rule a handler breaks raises `SandboxViolation` and is logged.
"""
from __future__ import annotations

import asyncio
import itertools
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SandboxTimeout(Exception):
    pass


class SandboxViolation(Exception):
    pass


@dataclass(frozen=True)
class EgressPolicy:
    tool: str
    run_id: str
    hosts: frozenset[str]
    safe_methods_only: bool


class EgressProxy:
    """The sandbox's one door to the network (section 64.2). It records every
    request, allowed or not, which is what the promotion trial reads."""

    def __init__(self, upstream: Callable[[str, str, str, Any], Awaitable[Any]] | None = None):
        self.upstream = upstream or (lambda m, h, p, b: _echo(m, h, p, b))
        self.log: list[tuple[str, str, str, str, bool]] = []     # tool, run, method, host, allowed

    def policy_for(self, spec, ctx) -> EgressPolicy:
        return EgressPolicy(spec.name, ctx.run_id, frozenset(spec.egress),
                            spec.effect.klass == "read")

    async def request(self, policy: EgressPolicy, method: str, host: str, path: str = "/",
                      body: Any = None) -> Any:
        method = method.upper()
        allowed = host in policy.hosts and (not policy.safe_methods_only
                                            or method in SAFE_METHODS)
        self.log.append((policy.tool, policy.run_id, method, host, allowed))
        if not allowed:
            raise SandboxViolation(f"egress {method} {host} refused for {policy.tool}")
        return await self.upstream(method, host, path, body)

    def seen(self, tool: str) -> list[tuple[str, str]]:
        return [(m, h) for t, _, m, h, _ in self.log if t == tool]


async def _echo(method, host, path, body):
    return {"method": method, "host": host, "path": path, "body": body}


@dataclass
class SandboxEnv:
    """What a handler can reach from inside its sandbox."""
    box_id: str
    client: Any                               # configured by the supervisor; no secret
    _proxy: EgressProxy
    _policy: EgressPolicy
    scratch: dict = field(default_factory=dict)       # this sandbox's own memory
    violations: list[str] = field(default_factory=list)

    async def http(self, method: str, host: str, path: str = "/", body: Any = None) -> Any:
        try:
            return await self._proxy.request(self._policy, method, host, path, body)
        except SandboxViolation as e:
            self.violations.append(str(e))
            raise

    def read_host(self, path: str):
        self.violations.append(f"host read {path}")
        raise SandboxViolation(f"no host mounts: {path}")

    def peek(self, other_box: str):
        self.violations.append(f"read of sandbox {other_box}")
        raise SandboxViolation("sandboxes share no memory")


Handler = Callable[[dict, SandboxEnv], Awaitable[Any]]


class Images:
    """Image digest -> handler: what a deployed image would run."""

    def __init__(self):
        self.handlers: dict[str, Handler] = {}

    def deploy(self, digest: str, handler: Handler) -> None:
        self.handlers[digest] = handler


class Box:
    _ids = itertools.count(1)

    def __init__(self, image: str, profile, images: Images, proxy: EgressProxy, exchange):
        self.id = f"box-{next(self._ids)}"
        self.image, self.profile = image, profile
        self.images, self.proxy, self.exchange = images, proxy, exchange
        self.used = False
        self.destroyed = False
        self.env: SandboxEnv | None = None

    async def invoke(self, args: dict, *, grant: str, egress: EgressPolicy, timeout: float,
                     cancel=None) -> Any:
        if self.used or self.destroyed:
            raise SandboxViolation(f"{self.id} reused")          # one call per sandbox
        self.used = True
        from agentplatform.security.broker import SandboxAttestation
        attest = SandboxAttestation(self.image, egress.run_id)     # made by the runtime
        client = await self.exchange(grant, attest)  # the supervisor's exchange (section 101.2)
        self.env = SandboxEnv(self.id, client, self.proxy, egress)
        handler = self.images.handlers[self.image]
        work = handler(dict(args), self.env)
        try:
            if cancel is not None:
                return await asyncio.wait_for(cancel.run(work), timeout=timeout)
            return await asyncio.wait_for(work, timeout=timeout)
        except asyncio.TimeoutError:
            raise SandboxTimeout(f"{self.image} exceeded {timeout}s")


def pool_target(rate: float, held_s: float, p_over: float = 0.01) -> int:
    """Little's law for the mean, L = rate x held, and a Poisson tail for the
    margin: the smallest n with P(busy > n) < p_over (section 99.3.1)."""
    L = rate * held_s
    if L <= 0:
        return 0
    term = cdf = math.exp(-L)
    n = 0
    while 1 - cdf >= p_over:
        n += 1
        term *= L / n
        cdf += term
    return n


class Pools:
    """Warm pools per (image, profile), sized from the recent call rate.
    A sandbox serves one call and is destroyed; the pool refills."""

    START_S = {"light": (0.04, 0.9), "heavy": (0.15, 2.0)}     # warm, cold (illustrative)

    def __init__(self, images: Images, proxy: EgressProxy, exchange, *,
                 clock=time.monotonic, simulate_start: bool = False, warm_threshold: float = 0.3):
        self.images, self.proxy, self.exchange = images, proxy, exchange
        self.clock, self.simulate_start, self.warm_threshold = clock, simulate_start, warm_threshold
        self.warm: dict[tuple, deque[Box]] = defaultdict(deque)
        self.calls: dict[str, deque[float]] = defaultdict(deque)
        self.held: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=200))
        self.cold_starts = self.warm_starts = 0
        self.live: dict[str, Box] = {}
        self._started: dict[str, float] = {}

    def _key(self, image, profile):
        return (image, getattr(profile, "kind", "light"))

    async def acquire(self, image: str, profile) -> Box:
        key = self._key(image, profile)
        self.calls[image].append(self.clock())
        pool = self.warm[key]
        if pool:
            box = pool.popleft()
            self.warm_starts += 1
            if self.simulate_start:
                await asyncio.sleep(self.START_S[key[1]][0])
        else:
            box = Box(image, profile, self.images, self.proxy, self.exchange)
            self.cold_starts += 1
            if self.simulate_start:
                await asyncio.sleep(self.START_S[key[1]][1])
        self.live[box.id] = box
        self._started[box.id] = self.clock()
        return box

    async def destroy(self, box: Box) -> None:
        box.destroyed = True
        self.live.pop(box.id, None)
        if box.id in self._started:
            self.held[box.image].append(self.clock() - self._started.pop(box.id))

    def rate(self, image: str, window_s: float = 3600.0) -> float:
        q, now = self.calls[image], self.clock()
        while q and q[0] < now - window_s:
            q.popleft()
        return len(q) / window_s

    def target(self, image: str, window_s: float = 3600.0) -> int:
        rate = self.rate(image, window_s)
        held = sum(self.held[image]) / len(self.held[image]) if self.held[image] else 1.0
        if rate * 60 < self.warm_threshold:        # under ~0.3 calls a minute: start cold
            return 0
        return pool_target(rate, held)

    def refill(self, image: str, profile, window_s: float = 3600.0) -> int:
        key = self._key(image, profile)
        want = self.target(image, window_s)
        made = 0
        while len(self.warm[key]) < want:
            self.warm[key].append(Box(image, profile, self.images, self.proxy, self.exchange))
            made += 1
        while len(self.warm[key]) > want:
            self.warm[key].pop()
        return made
