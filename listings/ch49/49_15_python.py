def research(question: str, ctx: RetrievalContext, deps) -> Answer:
    claims = deps.model.decompose_into_claims(question)     # section 48.3.2
    ev = EvidenceState.initial(question, claims)

    while (stop := should_stop(ev, ctx)) is None:
        gap = ev.next_gap()                                 # blocking, fewest attempts
        query = deps.model.query_for(gap, ev.known_entities) # section 49.1.1
        if query in gap.queries_tried:
            query = deps.model.query_for(gap, ev.known_entities,
                                         avoid=gap.queries_tried)
        with ctx.budget.reserve(Resource.RETRIEVALS, 1):
            hits = deps.retriever.search(query, k=8, acl=ctx.principal.groups)
        hits = deps.reranker.rank(query, hits, top=4)       # section 47.6
        ev.absorb(query, gap, hits, deps)

        for c in ev.contested_claims():                     # section 49.7
            ev.resolve(c, classify_contradiction, deps)

    answer = deps.model.answer_from_state(ev, stop.reason)
    answer.citations = ev.citations_for(answer)             # Chapter 50
    answer.gaps = [g.question for g in ev.gaps.values() if g.blocking]
    return answer
