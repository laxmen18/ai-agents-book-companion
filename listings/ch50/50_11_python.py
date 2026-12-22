@dataclass
class GroundedFact:
    text: str                      # the compacted statement
    citations: list[Citation]      # carried verbatim from the source spans
    established_at_step: int
    confidence: float
