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
