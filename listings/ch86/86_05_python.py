def dead_mans_switch(workflow: WorkflowDef, runs: WorkflowRuns, now: datetime) -> Alert | None:
    last = runs.last_success(workflow.name)
    grace = workflow.expected_interval * 1.5 + workflow.max_duration
    if last is None or now - last.finished_at > grace:
        return Alert(severity="page", owner=workflow.owner,
                     text=f"{workflow.name}: no successful run since "
                          f"{last.finished_at if last else 'ever'}")
    return None
