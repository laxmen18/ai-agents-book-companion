class RunBudget:
    """§72.6's reserve, then settle, over §43.5's stack: a reservation is
    held at every level above the run, or at none."""
    last_settled: float                                      # the last call's cost, for its event

    def __init__(self, stack: BudgetStack): ...
    async def reserve(self, estimate: CostEstimate) -> Reservation: ...   # or BudgetExhausted
    async def settle(self, r: Reservation, actual_usd: float) -> None: ...
    async def release(self, r: Reservation) -> None: ...     # for a call that never happened
    def hold(self, name: str, usd: float) -> None: ...       # set aside; spendable only by name
    def remaining(self) -> float: ...                        # USD, the least over every level
    def child(self, usd: float) -> "RunBudget": ...          # a sub-task's share, carved out


def admit_run(cfg: AgentConfig, stack: BudgetStack) -> RunBudget:
    run_budget = RunBudget(stack.child(run_allowance(cfg.budgets)))
    # Reserve the final-summary step up front (§72.6, option 2): a run that
    # spends its whole budget exploring must still be able to report.
    run_budget.hold("final_summary", estimate_summary_cost(cfg))
    return run_budget
