@dataclass
class Evidence:
    ev_id: str
    chunk_id: str
    doc_id: str
    text: str
    source: SourceRef                 # corpus, url, updated, authority tier
    found_by: str                     # the query that produced it
    hop: int
    relevance: float                  # reranker score (section 47.6)
    supports: set[str] = field(default_factory=set)   # claim ids
    contradicts: set[str] = field(default_factory=set)


@dataclass
class Claim:
    claim_id: str
    text: str                         # one atomic assertion
    status: ClaimStatus               # OPEN | SUPPORTED | CONTESTED | REFUTED
    supported_by: set[str] = field(default_factory=set)   # evidence ids
    confidence: float = 0.0


@dataclass
class Gap:
    gap_id: str
    question: str                     # what is still missing, as a question
    blocking: bool                    # can the answer be given without it
    attempts: int = 0
    queries_tried: list[str] = field(default_factory=list)
