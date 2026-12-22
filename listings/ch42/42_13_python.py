def run_claimed(run_id: str, cfg: WorkerConfig, deps: WorkerDeps) -> None:
    """One claim. Step the run until it stops by itself, is told to stop,
    cannot afford its next turn, or should give its worker to someone else."""
    store, kernel = deps.store, deps.agent.kernel
    ctx = resume(store, run_id, cfg.worker_id, deps.agent)          # section 39.4
    if ctx.state.status is RunStatus.SUSPENDED:                     # reconciliation parked it
        store.park(ctx.state, ctx.lease)
        return
    row = store.row(run_id)
    claim = Claim(run_id, priority=row["priority"])
    while ctx.state.status is RunStatus.RUNNING and not deps.shutdown.is_set():
        if reason := store.cancel_requested(run_id):
            raise Cancelled(reason)
        if deps.tenants.state_bytes_exceeded(row["tenant_id"]):     # section 42.7
            ctx.state.status = RunStatus.SUSPENDED                  # suspended, not killed
            ctx.state.resume = Resume.human(reason="tenant storage quota exceeded")
            store.park(ctx.state, ctx.lease)
            return
        if not deps.limiter.reserve_for(ctx):                       # section 42.5
            store.yield_run(run_id, cfg.worker_id, not_before=deps.limiter.retry_in(ctx))
            return
        try:
            ctx = kernel.advance(ctx)                               # one transition
        finally:
            deps.limiter.settle_for(ctx)                            # on the failure path too
        kernel.after_commit(ctx)
        claim.steps += 1
        if ctx.state.status is RunStatus.RUNNING and deps.scheduler.should_yield(claim):
            store.yield_run(run_id, cfg.worker_id)                  # section 40.4
            return
    if deps.health is not None and ctx.state.status is not RunStatus.RUNNING:
        deps.health.note_finished()
