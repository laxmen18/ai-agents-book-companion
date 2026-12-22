def act(task: UserRequest, ctx, deps) -> Action:
    allowed = deps.policy.actions_for(task)          # fixed before any reading
    findings = deps.reader.read_all(task.sources)    # quarantined, typed
    choice = deps.planner.choose(task, findings, among=allowed)
    assert choice.kind in allowed                    # structural, not requested
    return choice
