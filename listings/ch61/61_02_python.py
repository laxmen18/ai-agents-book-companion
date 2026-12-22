def score(e: EntryPoint) -> float:
    return TRUST_WEIGHT[e.trust] * math.log1p(e.writer_count) * REACH[e.max_reach]
