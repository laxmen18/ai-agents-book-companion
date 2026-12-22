class RefundAnswer(BaseModel):
    window_days: int
    applies_to: str
    conditions: list[str]
    source: SourceSpan          # doc_id + character offsets, per field
