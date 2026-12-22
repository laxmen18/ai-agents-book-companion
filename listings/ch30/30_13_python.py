def budget_for(step: int, window: int, reserve: int) -> ContextBudget:
    """Segment budgets as a function of progress. Fitted, not guessed:
    see section 30.10 for the procedure."""
    p = min(1.0, step / 40.0)                     # 0 at start, 1 by step 40
    return ContextBudget(
        window=window, output_reserve=reserve,
        segments={
            "identity":   2_500,                                  # fixed
            "tools":      6_000,                                  # fixed
            "task":         800,                                  # fixed
            "retrieved":  int(lerp(24_000,  8_000, p)),
            "trajectory": int(lerp( 2_000, 60_000, p)),
            "progress":   int(lerp(   400,  3_000, p)),
            "compacted":  int(lerp(     0, 12_000, p)),
            "restate":      250,                                  # section 30.3.4
        })
