@dataclass
class WorkJournal:
    task: str                              # verbatim, never paraphrased
    plan: list[Step]                       # what we intend to do
    decisions: list[DecisionNote]          # the drift defence
    established: list[Finding]             # facts confirmed by observation
    done: list[str]
    blocked: list[Blocker]
    out_of_scope: list[str]                # noticed, deliberately not doing
    files_touched: dict[str, str]          # path -> why

@dataclass
class DecisionNote:
    what: str                              # "extend Customer rather than add a model"
    why: str                               # one line
    at_step: int
    alternatives_rejected: list[str]
