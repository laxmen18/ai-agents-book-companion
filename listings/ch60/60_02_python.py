def find_deadlocks(waits: dict[AgentId, AgentId | None]) -> list[list[AgentId]]:
    """waits[a] = the agent a is blocked on, or None. Standard cycle detection."""
    cycles, colour = [], {}
    def visit(a, path):
        if colour.get(a) == GREY:
            cycles.append(path[path.index(a):])
            return
        if colour.get(a) == BLACK:
            return
        colour[a] = GREY
        if (b := waits.get(a)) is not None:
            visit(b, path + [b])
        colour[a] = BLACK
    for a in waits:
        visit(a, [a])
    return cycles
