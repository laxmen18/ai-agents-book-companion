@dataclass(frozen=True)
class Score:
    scorer: str
    version: int
    value: float | None        # 0..1 for quality scorers; raw for efficiency ones
    passed: bool | None        # None for purely numeric scorers (cost, steps)
    is_gate: bool              # invariant: failing it fails the run
    detail: dict               # the evidence: which refund, which claim, which test

class Scorer(Protocol):
    name: str
    version: int
    kind: Literal["exact", "structural", "executable", "judge", "metric"]
    is_gate: bool
    def score(self, task: EvalTask, snap: EnvSnapshot, trace: RunTrace) -> Score: ...
