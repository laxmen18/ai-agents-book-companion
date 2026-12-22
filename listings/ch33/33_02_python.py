def exhaustive(state, strategies: list[Action], check, depth: int = 2):
    """Viable when the action set is small, enumerable and reversible.
    25 nodes at 3 cents is 75 cents for a guaranteed answer."""
    for combo in itertools.product(strategies, repeat=depth):
        snap = snapshot(state)
        try:
            s = state
            for a in combo:
                s = apply(s, a)
                if check(s):
                    return combo[:combo.index(a) + 1]
        finally:
            restore(snap)                 # reversibility is load-bearing
    return None
