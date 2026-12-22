def answer(q: str, ctx: RetrievalContext, deps) -> Answer:
    q = deps.rewriter.standalone(q, ctx.recent_turns)      # section 48.3.1
    decision = should_retrieve(q, ctx, deps)               # section 48.5.1
    if not decision.retrieve:
        return deps.model.answer(q, ctx)

    shape = deps.clf.shape(q)      # SINGLE_FACT | MULTI_PART | EXPLORATORY
    if shape is Shape.SINGLE_FACT:
        hits = deps.retriever.search(q, k=8, acl=ctx.principal.groups)
        ans = deps.model.answer_from(q, hits, ctx)
        if ans.grounded:                                   # section 49.5
            return ans
        # Fall through: the cheap path was tried and was not sufficient.
        ctx.note("single-shot retrieval was insufficient; escalating")
    return deps.agent.run(q, ctx, budget=ESCALATED_BUDGET)
