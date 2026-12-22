@dataclass
class RetrievalCase:
    query: str
    relevant_doc_ids: set[str]      # the ones that MUST appear
    sufficient: bool                # can the question be answered from these alone
    query_type: QueryType           # FACTUAL | IDENTIFIER | MULTI_HOP | CONCEPTUAL
    source: Literal["mined", "assisted", "expert"]
