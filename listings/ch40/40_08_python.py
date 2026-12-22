def turn_loop(g: TaskGraph, gs: GraphState, loop_id: str, deps) -> str:
    """One pass of a loop's body has finished. Returns 'exit', 'again', or
    the reason the loop is being stopped."""
    loop = g.loops[loop_id]
    st = gs.loop_state.setdefault(loop_id, LoopState())
    body = g.descendants(loop_id)
    values = ArtifactValues(gs, deps)

    st.iterations += 1
    st.cost_usd = sum(gs.cost.get(i, 0.0) for i in body)
    try:
        measured = loop.progress.measure(values)
        tools = deps.tools if loop.until.kind == "tool_check" else None
        finished = evaluate(loop.until.expr, values, tools, deps.capability)
    except CheckError as exc:
        return f"{loop_id}: cannot be checked ({exc})"
    if st.best is None or loop.progress.improved(st.best, measured):
        st.best, st.iterations_without_progress = measured, 0
    else:
        st.iterations_without_progress += 1
    if finished:
        gs.done.add(loop_id)
        return "exit"
    if reason := loop.guard.check(loop_id, gs):
        return reason
    for i in body:                      # a node can become ready again
        gs.done.discard(i)
        gs.loop_state.pop(i, None)      # a loop inside this one starts over
    return "again"
