def make_queries(question: str, model) -> Queries:
    return Queries(
        dense=question,                             # verbatim; it is a good one
        lexical=model.extract_terms(question),      # keywords and identifiers
        filters=model.extract_filters(question),    # dates, types, entities
    )
