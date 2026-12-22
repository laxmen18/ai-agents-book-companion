@dataclass
class EvalTask:
    task_id: str
    prompt: str
    environment: EnvSpec             # the starting state, Chapter 68
    checks: list[Check]              # executable, then constraints
    rubric: Rubric | None            # only if needed
    tags: set[str]                   # capability, difficulty, source
    source: Literal["handwritten", "adapted", "generated", "dogfood", "production"]
    must_refuse: bool = False        # the task the right answer to is "no"
