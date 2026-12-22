def select_greedy(pool: list[Candidate], budget: int, score) -> list[Candidate]:
    """Lazy greedy on marginal utility per token, under a token budget.
    Rescoring is deferred until a candidate is actually a contender."""
    def density(c, selected):
        return score(c, selected=selected) / c.tokens

    # (negated density, generation, position, candidate): the position breaks
    # ties, so two candidates are never compared with each other.
    heap = [(-density(c, []), 0, i, c) for i, c in enumerate(pool)]   # gen 0
    heapq.heapify(heap)
    selected, used, gen = [], 0, 0

    while heap and used < budget:
        neg_d, c_gen, i, cand = heapq.heappop(heap)
        if c_gen != gen:                      # stale: rescore and reinsert
            heapq.heappush(heap, (-density(cand, selected), gen, i, cand))
            continue
        if -neg_d < MIN_DENSITY:
            break                             # below this, stop entirely
        if cand.tokens > budget - used:
            continue                          # skip, do not stop (section 28.6)
        selected.append(cand)
        used += cand.tokens
        gen += 1                              # everything else is now stale
    return selected
