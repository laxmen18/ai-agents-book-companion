def dispatch(self, task: WorkerTask, parent: Capability) -> WorkerResult:
    if parent.depth >= self.cfg.max_depth:
        raise DelegationRefused(
            f"at depth {parent.depth}; this subtask must be completed "
            f"directly rather than delegated further")
    child = parent.derive(share=task.budget.usd / parent.budget.usd,   # depth + 1, and
                          permissions=task.permissions)   # the budget taken, inside
    ...
