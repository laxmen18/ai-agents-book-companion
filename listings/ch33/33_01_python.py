def react_is_dfs(agent, task) -> Result:
    """What a ReAct agent with an undo action is doing, written as the
    search it actually is. Note the two missing pieces."""
    stack = [(agent.initial_state(task), [])]
    while stack:
        state, path = stack.pop()
        if agent.is_done(state):
            return Result(path)
        # b == 1: the model proposes ONE action, not a set.
        action = agent.next_action(state)
        stack.append((agent.apply(state, action), path + [action]))
        # No depth limit. No cycle detection. Section 11.6's budget and
        # fingerprint checks are the only things standing between this and
        # an infinite descent.
    return Result(None)
