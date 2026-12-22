def resolve_against(c: Candidate, near: list[MemoryRecord], stores) -> None:
    verdict = classify_relation(c, near)        # same | contradicts | unrelated
    if verdict.relation == "same":
        stores.semantic.merge(verdict.target, c)
    elif verdict.relation == "contradicts":
        if c.source == "user_stated" and verdict.target.source == "extracted":
            stores.semantic.supersede(verdict.target, c)        # rule 2
        elif c.source == verdict.target.source and c.asserted_at > \
                verdict.target.asserted_at and verdict.confident:
            stores.semantic.supersede(verdict.target, c)        # rule 3
        else:
            stores.semantic.mark_conflicting(verdict.target, c)  # rule 5
    else:
        stores.semantic.put(c)
