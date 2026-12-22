@dataclass
class AssistantMemory:
    id: str
    kind: Literal["profile", "preference", "person", "commitment", "episode"]
    content: str                      # "Prefers no meetings before 10:00"
    source: Literal["stated", "observed", "inferred"]
    evidence: list[str]               # message ids, calendar events
    confidence: float
    confirmed: bool                   # the user has seen and accepted it
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None       # commitments expire; preferences may not
    visibility: Literal["shown", "hidden_sensitive"] = "shown"
