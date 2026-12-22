def still_wanted(ctx: RunContext, deps) -> bool:
    if ctx.state.suspended_at is None:
        return True                         # it was never paused
    paused_for = time.time() - ctx.state.suspended_at
    if paused_for < deps.cfg.confirm_after_s:
        return True
    if ctx.state.session_id and deps.sessions.is_active(ctx.state.session_id):
        return True
    return deps.tasks.is_still_open(ctx.state.task_id)   # the record of record
