async def run_flow(flow: FlowRequest, pool: BrowserPool, broker: SessionBroker):
    worker = await pool.acquire(site=flow.site)
    ctx = await worker.new_context()                     # fresh, isolated
    session = await broker.session_for(flow.customer, flow.site, flow.id)
    try:
        await ctx.apply_session(session)
        return await execute_definition(flow.definition, ctx, flow)
    finally:
        await safe(ctx.logout_if_supported(flow.site))
        await safe(ctx.close())
        await broker.release(session)                    # revoke if not closed cleanly
        worker.flows_served += 1
        if worker.flows_served >= pool.max_flows or await worker.rss() > pool.max_rss:
            await pool.recycle(worker)
        else:
            await pool.release(worker)
