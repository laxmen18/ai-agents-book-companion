def drive(rs: RunState, ctx) -> RunState:
    while rs.state not in TERMINAL:
        event = ctx.next_event(rs)      # calls the model, runs tools, waits
        rs = step(rs, event, ctx)
        ctx.checkpoint(rs)              # a no-op in this chapter; Chapter 39
        if rs.state in SUSPENDABLE and ctx.should_suspend(rs):
            return rs                   # release the process; resume later
    return rs
