def simulated_procedures(trace, messages) -> list[Finding]:
    """Find places where the agent computed something it could have run.
    Run this weekly over production traces; the output is a work list."""
    out = []
    for i, m in enumerate(messages):
        if m.role != "assistant" or not m.content:
            continue
        kind = route_subproblem(m.content)
        if kind and not _called_interpreter_within(trace, step=i, window=1):
            out.append(Finding(step=i, kind=kind, text=m.content[:200]))
    return out
