@dataclass
class MemoryEntry:
    key: str
    value: Any
    written_by: AgentId              # never optional
    derived_from: list[SourceRef]    # Chapter 50's attribution
    confidence: float
    written_at: float
    ttl_s: float | None              # section 29.5's decay
