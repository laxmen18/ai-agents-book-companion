class StepSignals(Protocol):
    step: int
    repeats: int                              # section 11.6.2's loop counter
    just_failed: bool                         # the last tool call returned an error
    pending_effect_class: Effect | None       # what the next call would do (20.3)
    def budget_exceeded(self) -> bool: ...
    def verified_complete(self) -> bool: ...  # a check passed, chapter 37
    def steps_since_new_information(self) -> int: ...

def effort_for(rs: StepSignals, step_kind: str) -> str:
    """High effort where being wrong is expensive or the decision is hard;
    low effort for the mechanical majority of steps."""
    if step_kind in ("plan", "replan", "final_answer"):
        return "high"
    if rs.pending_effect_class == Effect.DESTRUCTIVE:
        return "high"                     # section 34.1.1's one-shot argument
    if rs.repeats > 0 or rs.just_failed:
        return "medium"                   # it is stuck; give it more room
    return "low"
