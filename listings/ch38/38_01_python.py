@dataclass(frozen=True)
class Identity:
    task_id: str
    session_id: str
    run_id: str
    turn_id: str | None      # None for background work with no user waiting
    step: int
