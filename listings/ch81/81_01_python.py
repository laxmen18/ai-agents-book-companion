def candidate_tables(question: str, catalogue: Catalogue, k: int = 8) -> list[TableCard]:
    hits = catalogue.search(question, k=40)               # hybrid: names, descriptions
    scored = []
    for t in hits:
        if t.status == "deprecated":
            continue                                       # never offered
        prior = (2.0 if t.status == "certified" else 0.0) \
              + 0.5 * math.log1p(t.distinct_users_90d) \
              - (3.0 if t.hours_since_load > t.expected_load_hours * 3 else 0.0)
        scored.append((t.relevance + prior, t))
    return [TableCard.from_table(t) for _, t in sorted(scored, reverse=True)[:k]]
