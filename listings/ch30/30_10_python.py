def reassemble(in_context: list[Candidate], pool: list[Candidate],
               budget: ContextBudget, score) -> list[Candidate]:
    """Eviction and admission in one pass. What the retrieved segment holds
    now competes with the pool on equal terms; pinned segments are not
    candidates, so nothing here can evict them."""
    return select_greedy(in_context + pool, budget.segments["retrieved"], score)
