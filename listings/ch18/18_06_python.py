def rebuild(run_id: str, events: list[Event], ctx) -> RunState:
    rs = RunState(run_id=run_id)
    for e in events:
        rs = step(rs, e, ctx.replay_mode())
    return rs
