class Segment(Protocol):
    name: str
    stability: Literal["static", "session", "append", "rewritten"]
    def candidates(self, state: RunState) -> list[Candidate]: ...
    def render(self, chosen: list[Candidate]) -> str: ...

class Scorer(Protocol):
    def __call__(self, c: Candidate, *, selected: list[Candidate],
                 state: RunState) -> float: ...

class Compressor(Protocol):
    def __call__(self, c: Candidate, budget_tokens: int) -> Candidate: ...

@dataclass
class AssembledContext:
    messages: list[Message]
    segment_tokens: dict[str, int]      # for section 30.9.3 and the incident report
    prefix_hash: str                    # for section 30.7.2's watcher
    dropped: list[tuple[str, str]]      # (item id, reason) -- keep this

    @property
    def token_count(self) -> int:
        return sum(self.segment_tokens.values())
