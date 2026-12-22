SEARCH = Tool(
    name="search_policies",
    description=(
        "Search the company policy corpus. Returns passages with their "
        "document id and last-updated date. Prefer specific noun phrases "
        "and identifiers over full sentences. Returns nothing if no passage "
        "scores above threshold, which means the corpus does not cover it."
    ),
    schema={"query": str, "k": int, "updated_after": str | None},
    permissions=frozenset({"read:policies"}),
    cost=CostModel(usd=0.0008, latency_s=0.4),     # section 34.6 uses this
    effect=Effect.READ)
