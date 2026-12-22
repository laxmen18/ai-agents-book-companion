def mmr(candidates: list[Chunk], q_vec, k: int, lam: float = 0.7) -> list[Chunk]:
    """Greedy maximal marginal relevance. `lam` = 1.0 is pure relevance."""
    selected: list[Chunk] = []
    pool = list(candidates)
    while pool and len(selected) < k:
        best, best_score = None, -math.inf
        for c in pool:
            rel = cos(c.vec, q_vec)
            red = max((cos(c.vec, s.vec) for s in selected), default=0.0)
            score = lam * rel - (1 - lam) * red
            if score > best_score:
                best, best_score = c, score
        selected.append(best)
        pool.remove(best)
    return selected
