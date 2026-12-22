@dataclass
class RunEvaluation:
    task_id: str
    seed: int
    outcome: OutcomeScore            # the objective
    process: list[StepCheck]         # the diagnostics
    invariants: list[InvariantCheck] # must pass regardless of outcome
    cost: Spend
    steps: int
