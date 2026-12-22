"""trace.py: the smallest useful trace."""
from dataclasses import dataclass, field, asdict
from typing import Any, Literal
import json, time, uuid


@dataclass
class Span:
    run_id: str
    step: int
    kind: Literal["model", "tool"]
    name: str                                # model name, or tool name
    started_at: float
    duration_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


class Trace:
    def __init__(self, run_id: str | None = None):
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.spans: list[Span] = []

    def record(self, **kw) -> Span:
        span = Span(run_id=self.run_id, **kw)
        self.spans.append(span)
        return span

    def note(self, what: str, **attributes) -> None:
        """Not printed: an annotation on the run, outside any step (Ch 39)."""
        self.__dict__.setdefault("notes", []).append({"what": what, **attributes})

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(asdict(s)) for s in self.spans)

    @property
    def total_tokens(self) -> tuple[int, int]:
        return (sum(s.input_tokens for s in self.spans),
                sum(s.output_tokens for s in self.spans))
