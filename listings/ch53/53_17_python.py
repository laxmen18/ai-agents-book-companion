def next_hypothesis(inv: Investigation) -> Hypothesis:
    # Prefer cheap tests that split the remaining space, not likely causes.
    return max(inv.hypotheses,
               key=lambda h: h.eliminates_fraction / max(h.cost, 0.01))
