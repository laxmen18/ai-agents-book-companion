@dataclass
class MemoryRecord:
    memory_id: str
    subject: str
    kind: str                       # fact | preference | state
    text: str
    source: str                     # user_stated | extracted | system
    confidence: float
    asserted_at: float              # epoch seconds; TIMESTAMPTZ at rest
    valid_until: float | None = None
    superseded_by: str | None = None
    last_used_at: float | None = None
    use_count: int = 0
