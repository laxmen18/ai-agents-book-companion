class DocSummary(BaseModel):
    doc_id: str
    relevant: bool
    key_points: list[str] = Field(max_length=5)
    supporting_spans: list[SourceSpan]        # Chapter 50's attribution
    confidence: float
