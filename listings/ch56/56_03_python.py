@dataclass
class FlowState:
    flow: str                          # "checkout"
    step: str                          # "payment_details"
    entered_at: int                    # step number
    url_pattern: str                   # what the URL should look like here
    landmarks: list[str]               # accessible names that should be present
    can_return_to: list[str]           # earlier steps reachable without redoing work
    committing_steps: frozenset[str] = frozenset()   # steps that spend, send or delete
    commit_description: str = ""       # what a person is asked to approve there
