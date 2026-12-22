def beam_diversity(beams: list) -> float:
    """Mean pairwise distance among the beams. Falling toward 0 means you
    are paying k times for one search."""
    if len(beams) < 2:
        return 0.0
    vecs = embed([b.summary() for b in beams])
    dists = [1 - cosine(vecs[i], vecs[j])
             for i, j in combinations(range(len(beams)), 2)]
    return sum(dists) / len(dists)
