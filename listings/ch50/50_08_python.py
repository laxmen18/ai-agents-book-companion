def pick_threshold(cases, ratio: float) -> float:
    best, best_cost = None, math.inf
    for tau in [i / 100 for i in range(30, 96)]:
        fab = rate(cases, answerable=False, answered_above=tau)
        over = rate(cases, answerable=True, abstained_below=tau)
        cost = fab * ratio + over
        if cost < best_cost:
            best, best_cost = tau, cost
    return best
