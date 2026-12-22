GAP_QUERY = """You are searching a corpus to close ONE specific gap.

Gap: {gap.question}
Entities already found that may be relevant: {entities}
Queries already tried for this gap, which returned nothing useful:
{tried}

Write ONE search query that is materially different from the tried
queries. If an entity above is the missing link, put it in the query
verbatim. Prefer specific noun phrases and identifiers over sentences.
Query:"""
