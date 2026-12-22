async def hedged(call: ToolCall, ctx, p95_s: float) -> str:
    """Only for reads (43.3.3). The second request is a duplicate, not a
    retry: the first is still running."""
    if ctx.tools.effect_class(call.name) != Effect.READ:
        raise NotHedgeable(call.name)
    send = lambda: asyncio.ensure_future(
        asyncio.to_thread(ctx.tools.execute, call, ctx.capability))
    first = send()
    done, _ = await asyncio.wait({first}, timeout=p95_s)
    if done:
        return first.result()
    if not ctx.retry_budget.allow():        # a hedge spends the same budget
        return await first
    second = send()
    done, pending = await asyncio.wait({first, second},
                                       return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()                       # section 41.4: safe, these are reads
    return next(iter(done)).result()
