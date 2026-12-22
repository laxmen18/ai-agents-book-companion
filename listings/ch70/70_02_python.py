def guardrail_tripped(cand_events: int, cand_n: int, base_events: int,
                      base_n: int, rel_threshold: float, min_n: int = 500) -> bool:
    if cand_n < min_n:
        return False                                  # not enough data to judge
    c_lo, _ = wilson(cand_events, cand_n)
    _, b_hi = wilson(base_events, base_n)
    return c_lo > b_hi * (1 + rel_threshold)          # clearly worse, not noisily worse
