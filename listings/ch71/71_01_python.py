@dataclass
class Span:
    trace_id: str                # one per run, survives resume (section 71.3)
    span_id: str
    parent_id: str | None        # the tree
    run_id: str
    step: int | None             # None for run-level spans
    kind: Literal["run", "step", "context", "model", "tool", "retrieval",
                  "policy", "approval", "checkpoint", "subagent"]
    name: str
    started_at: float
    duration_ms: float
    status: Literal["ok", "error", "cancelled"] = "ok"
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    attributes: dict[str, Any] = field(default_factory=dict)
    payload_ref: str | None = None   # pointer to captured content, section 71.4

@dataclass
class SpanEvent:                 # not the run-log Event of sections 18.4.2 and 39.7
    trace_id: str
    span_id: str                 # the span it occurred within
    at: float
    name: str                    # "compaction.triggered", "budget.warning", ...
    attributes: dict[str, Any] = field(default_factory=dict)
