def research(question: str, ctx: RetrievalContext, deps) -> Answer:   # 48.2's context
    ev = EvidenceState.for_question(question, deps)      # section 49.3
    while True:
        stop = should_stop(ev, ctx)                      # section 49.2.1
        if stop:
            return synthesize(ev, stop.reason, deps)
        gap = deps.model.next_gap(ev)        # what is still missing, in words
        query = deps.model.query_for(gap, ev.known_entities)
        hits = deps.retriever.search(query, k=8, acl=ctx.principal.groups)
        ev.absorb(query, gap, hits, deps)                # dedup, score, link
