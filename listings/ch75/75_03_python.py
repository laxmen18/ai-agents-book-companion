@dataclass(frozen=True)
class FailureReport:
    what_was_done: list[str]      # completed steps, in plain words
    what_was_not: list[str]       # remaining parts of the task
    why: str                      # the reason, in terms the user can act on
    next: list[NextOption]        # retry, hand to a person, continue manually
    artifacts: list[ArtifactRef]  # everything produced so far, kept and linked
    resume_token: str | None      # resume from here after the user fixes something
