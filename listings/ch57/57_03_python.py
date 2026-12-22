SUMMARIZE_DOC = Tool(
    name="summarize_document",
    description="Reads one document and returns a structured summary...",
    schema=DocSummary.json_schema(),
    handler=lambda doc_id, focus: sub_context(...),   # a model call inside
    cost=CostModel(usd=0.02, latency_s=4.0),
    effect=Effect.READ)
