class ResearchTask(BaseModel):
    question: str                    # prose, deliberately
    must_cover: list[str]            # structured
    must_not: list[str]              # structured, section 58.1.1
    max_words: int
    citation_required: bool
    sources_allowed: list[str]
    context_notes: str = ""          # prose, for what the schema cannot say
