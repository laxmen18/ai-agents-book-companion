@dataclass(frozen=True)
class Loop:
    """Declared on a compound node. Its subtree is the body; going round
    again means its leaves become ready again."""
    until: Criterion                    # checked by the executor after each pass
    progress: Progress
    terminates_because: str             # one sentence; validate_loops insists
    guard: LoopGuard = field(default_factory=LoopGuard)
