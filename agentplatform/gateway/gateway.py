"""gateway.py: the model gateway's request path (section 97.7).

`complete` resolves the route, tries the response cache, then tries each
candidate model in turn; `_call_with_retries` spends one deadline across
rate-limit waits, retries and fallbacks; `_account` prices the call under
the table in force, settles the kernel's budget ticket and writes the usage
record. Provider keys live in the adapters' transports and nowhere else.
"""
from __future__ import annotations

import asyncio
import random
from decimal import Decimal
from itertools import count
from time import monotonic
from typing import AsyncIterator

from agentplatform.gateway.catalogue import Catalogue, ModelEntry, check_supported
from agentplatform.gateway.errors import (MAX_ATTEMPTS, NON_RETRYABLE, AllModelsFailed,
                                          NoModelAvailable, ProviderError,
                                          RetryableExhausted)
from agentplatform.gateway.routing import resolve
from agentplatform.gateway.usage import UsageRecord
from agentplatform.types import CostEstimate, Delta, ModelRequest, ModelResponse, Usage

CHARS_PER_TOKEN = 4          # a conservative estimate for reservations (section 72.6)
BACKOFF_BASE_S = {"overloaded": 0.5, "server_error": 0.5, "timeout": 0.2,
                  "rate_limited": 1.0, "auth": 0.0}
BACKOFF_CAP_S = 8.0


def estimate_tokens(req: ModelRequest, entry: ModelEntry) -> int:
    """Input estimated from characters, plus the output cap: what a call may
    take from the bucket before the provider says what it took."""
    chars = sum(len(m.content or "") + sum(len(str(c.arguments)) for c in m.tool_calls)
                for m in req.messages) + sum(len(str(t)) for t in req.tools)
    return chars // CHARS_PER_TOKEN + min(req.max_output, entry.max_output)


def remaining(deadline: float) -> float:
    return max(0.0, deadline - monotonic())


async def sleep_with_jitter(cls: str, attempt: int, retry_after: float | None,
                            deadline: float) -> None:
    """Back off before the next attempt: the provider's indicated delay if it
    gave one, else exponential with full jitter (section 24.2). A wait that
    would pass the deadline is not taken: the model is given up on now."""
    if retry_after is not None:
        delay = retry_after
    else:
        delay = random.uniform(0, min(BACKOFF_CAP_S, BACKOFF_BASE_S.get(cls, 0.5) * 2 ** (attempt - 1)))
    if delay >= remaining(deadline):
        raise RetryableExhausted(cls)
    await asyncio.sleep(delay)


class Gateway:
    def __init__(self, catalogue, routes, adapters, limiter, health, budgets,
                 cache, usage, tracer, evals):
        self.catalogue, self.routes, self.adapters = catalogue, routes, adapters
        self.limiter, self.health, self.budgets = limiter, health, budgets
        self.cache, self.usage, self.tracer, self.evals = cache, usage, tracer, evals

    async def complete(self, req: ModelRequest, ctx: CallContext) -> ModelResponse:
        route = self.routes.get(ctx.product, ctx.route_hint)
        deadline = monotonic() + route.deadline_s
        with self.tracer.span("gateway.complete", ctx.trace, product=ctx.product,
                              hint=ctx.route_hint) as span:
            candidates = resolve(route, self.catalogue, self.health, self.evals, ctx.product)
            if not candidates:
                raise NoModelAvailable(route.hint, route.on_exhausted)   # kernel: pause or fail

            if req.cacheable:
                hit = await self.cache.get(req, candidates[0], ctx)
                if hit is not None:
                    span.set(cache="response_hit")
                    await self.budgets.settle(ctx.budget_ticket, Decimal(0))
                    return hit

            last_error = None
            for entry in candidates:
                depth = route.chain.index(entry.id)         # place in the route, not the list
                check_supported(req, entry)                 # §97.2.1
                try:
                    resp = await self._call_with_retries(req, entry, ctx, deadline)
                except RetryableExhausted as e:
                    last_error = e
                    self.health.record_failure(entry, e.error_class)
                    span.event("fallback", from_model=entry.id, reason=e.error_class)
                    continue
                resp = resp.with_provenance(served_by=entry.provider_model,
                                            model_id=entry.id, fallback_depth=depth)
                await self._account(resp, entry, ctx, depth)
                if req.cacheable:
                    await self.cache.put(req, entry, ctx, resp)
                return resp
            raise AllModelsFailed(route.hint, last_error)

    async def _call_with_retries(self, req, entry, ctx, deadline) -> ModelResponse:
        adapter = self.adapters[entry.provider]
        for attempt in count(1):
            est = estimate_tokens(req, entry)
            await self.limiter.acquire(entry, ctx.tenant, est,
                                       timeout=deadline - monotonic())
            try:
                raw = await adapter.send(entry, req, timeout=remaining(deadline))
                self.health.record_success(entry)
                return adapter.decode(raw, attempt=attempt)
            except ProviderError as e:
                cls = e.error_class                          # §97.2.2
                if cls in NON_RETRYABLE:
                    raise                                    # to the kernel as is
                self.limiter.refund(entry, ctx.tenant, est)  # nothing was consumed
                if attempt >= MAX_ATTEMPTS[cls] or not self.limiter.retry_budget_ok(entry):
                    raise RetryableExhausted(cls) from e
                await sleep_with_jitter(cls, attempt, e.retry_after, deadline)

    async def _account(self, resp, entry, ctx, depth) -> None:
        price = self.catalogue.price(entry, at=resp.completed_at)
        cost = price.cost(resp.usage)
        self.limiter.reconcile(entry, ctx.tenant, resp.usage)     # actual vs estimate
        await self.budgets.settle(ctx.budget_ticket, cost)        # run, product, tenant
        self.usage.write(UsageRecord.from_response(resp, ctx, entry, price, cost, depth))

    def price(self, req: ModelRequest, product: str | None = None,
              hint: str | None = None) -> CostEstimate:
        """What a step may cost, for the kernel's reservation (section 72.6):
        input estimated, output at its cap, uncached. On the route's primary
        when the product is named; otherwise on the dearest model in the
        catalogue that could serve it, which is what section 96.5.1's
        `price(req)` must assume. The settlement replaces it with the actual."""
        if product is not None:
            entries = [self.catalogue[self.routes.get(product, hint).chain[0]]]
        else:
            entries = [e for e in self.catalogue.entries.values() if req.needs() <= e.supports]
        best = None
        for entry in entries:
            est = estimate_tokens(req, entry)
            out = min(req.max_output, entry.max_output)
            p = self.catalogue.price(entry, at=datetime_now())
            usd = p.cost(Usage(input_tokens=est - out, output_tokens=out))
            if best is None or usd > best.usd:
                best = CostEstimate(usd, est - out, out)
        return best

    async def stream(self, req: ModelRequest, ctx) -> AsyncIterator[Delta]:
        """The answer in pieces. Retries and fallbacks happen before the first
        byte, never after: a stream that broke halfway is an error to the
        kernel, which has the partial text in its trace. The adapters here
        deliver whole responses, so the pieces are cut from one; the kernel
        sees the same sequence either way."""
        t0 = monotonic()
        resp = await self.complete(req, ctx)
        words = (resp.message.content or "").split(" ")
        first = True
        for i, w in enumerate(words):
            if first:
                resp = resp.__class__(**{**resp.__dict__,
                                         "ttft_ms": int((monotonic() - t0) * 1000)})
                first = False
            yield Delta(text=w if i == 0 else " " + w)
        for call in resp.message.tool_calls:
            yield Delta(tool_call=call)
        yield Delta(done=True, response=resp)


def datetime_now():
    from agentplatform.types import utcnow
    return utcnow()
