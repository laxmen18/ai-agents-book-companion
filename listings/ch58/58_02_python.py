@dataclass
class BudgetShare:
    """Money one agent may spend. Giving some away moves it: what a worker
    is handed, the supervisor no longer has (section 60.9)."""
    usd: float

    def take(self, share: float) -> "BudgetShare":
        taken = self.usd * share
        self.usd -= taken
        return BudgetShare(taken)

    def split_among(self, subtasks) -> dict[str, "BudgetShare"]:
        each = self.usd * 0.8 / max(len(subtasks), 1)   # a fifth stays with the supervisor
        self.usd -= each * len(subtasks)
        return {s.id: BudgetShare(each) for s in subtasks}


@dataclass(frozen=True)
class WorkerTask:
    subtask_id: str
    instruction: str                # what this worker must do
    original_task: str              # VERBATIM, section 58.2
    inputs: dict[str, ArtifactRef]  # references, not content
    output_schema: type[BaseModel]  # what it must return
    budget: BudgetShare
    permissions: frozenset[str]     # never wider than the supervisor's own
    deadline: float
    must_not: list[str]             # scope guards: "do not modify files"

@dataclass
class WorkerResult:
    subtask_id: str
    status: Literal["ok", "partial", "failed", "refused"]
    value: BaseModel | None         # conforms to output_schema
    evidence: list[Citation]        # Chapter 50: what supports the value
    confidence: float
    what_i_did_not_do: list[str]    # the honest gaps
    spend: Spend
