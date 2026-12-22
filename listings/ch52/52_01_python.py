GREP = Tool(
    name="search_code",
    description=(
        "Regex search across the repository, like ripgrep. Returns "
        "file:line with surrounding context. This is usually the right "
        "first tool: if you know any identifier, string, or error message, "
        "search for it exactly before anything else."
    ),
    schema={"pattern": str, "glob": str | None, "case_sensitive": bool,
            "max_results": int, "context_lines": int},
    cost=CostModel(usd=0.0, latency_s=0.05),
    effect=Effect.READ)
