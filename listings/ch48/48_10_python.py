@dataclass
class Candidate:
    chunk: Chunk
    score: float
    tokens: int
    parent_tokens: int          # cost if the parent is returned instead

def select(cands: list[Candidate], budget: int, lam: float = 0.7) -> list[Chunk]:
    """Greedy submodular selection under a TOKEN budget (section 47.1)."""
    chosen, spent = [], 0
    pool = list(cands)
    while pool:
        best, best_ratio = None, 0.0
        for c in pool:
            if spent + c.tokens > budget:
                continue
            red = max((sim(c.chunk, x) for x in chosen), default=0.0)
            marginal = lam * c.score - (1 - lam) * red
            ratio = marginal / c.tokens          # value per token, not value
            if ratio > best_ratio:
                best, best_ratio = c, ratio
        if best is None:
            break
        chosen.append(best.chunk)
        spent += best.tokens
        pool.remove(best)
    return chosen
