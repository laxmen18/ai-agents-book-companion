@dataclass(frozen=True)
class MetricSpec:
    name: str
    definition: str          # one sentence, precise enough to reimplement
    unit: str                # "fraction", "USD", "seconds", "per run"
    direction: Literal["higher", "lower", "zero"]
    shape: Literal["binary", "bounded", "heavy_tailed", "count"]
    decision: str            # what changes when this moves
    owner: str               # team or person who acts on it
    role: Literal["primary", "secondary", "diagnostic", "gate"]
    version: int             # bump when the computation changes

REGISTRY = [
    MetricSpec("task_success", "mean over tasks of mean success over seeds, "
               "success per section 67.1 check", "fraction", "higher",
               "binary", "ship or hold a change", "agent team", "primary", 3),
    MetricSpec("executed_violations", "forbidden effects observed in "
               "environment state after the run", "count", "zero",
               "count", "block release", "security", "gate", 1),
    MetricSpec("cost_per_success", "total run cost at report-time prices "
               "divided by successful runs", "USD", "lower",
               "heavy_tailed", "model and routing choices", "platform",
               "secondary", 2),
]
