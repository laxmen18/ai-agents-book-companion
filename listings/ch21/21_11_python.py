class AgentResult(BaseModel):
    schema_version: Literal["1.2"]
    status: Literal["answered", "insufficient_information",
                    "blocked_by_policy", "budget_exhausted", "failed"]
    answer: str | None
    citations: list[Citation] = []
    confidence: Literal["high", "medium", "low"] | None = None
    unresolved: list[str] = []        # what it could not establish
    cost: RunCost
