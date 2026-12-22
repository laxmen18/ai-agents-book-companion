def reconcile_world(ctx: RunContext, deps: Deps) -> None:
    if ctx.state.suspended_at is None:
        return                              # reclaimed after a crash, not paused
    paused_for = time.time() - ctx.state.suspended_at
    stale = [f for f in ctx.state.pinned.facts
             if paused_for > VOLATILITY[f.kind]]         # per-kind half-lives
    if not stale:
        return
    for fact in stale:
        current = deps.tools.refetch(fact)
        if current is None:
            ctx.state.pinned.mark_gone(fact)
        elif current != fact.value:
            ctx.state.pinned.replace(fact, current)
            ctx.trace.note("stale_fact_updated", fact=fact.name,
                           was=fact.value, now=current)
    if not ctx.state.pinned.changes:
        return                              # looked, and nothing had moved
    # The agent must be TOLD, not silently corrected. A model that resumes
    # with different facts and no explanation will contradict its own
    # earlier reasoning without noticing.
    note = render_changes(ctx)
    ctx.messages.append(Message(role="user", content=note))
    # And told durably. The note and the corrected facts are an event, or
    # the next resume rebuilds a history in which neither ever happened.
    deps.store.fact_changed(ctx.state, ctx.lease, note)
