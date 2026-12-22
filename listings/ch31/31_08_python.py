def bisect_context(task, assemble_fn, segments: list[str], n: int = 5):
    """Halve the context, measure, repeat. Four rounds localises a failure
    to an eighth of the context and needs no theory about the cause."""
    active = list(segments)
    while len(active) > 1:
        a, b = active[:len(active) // 2], active[len(active) // 2:]
        sa = success_rate(task, assemble_fn(only=a), n)
        sb = success_rate(task, assemble_fn(only=b), n)
        if abs(sa - sb) < NOISE_FLOOR:
            return {"inconclusive": True, "halves": (a, b), "rates": (sa, sb)}
        active = a if sa < sb else b        # follow the FAILING half
    return {"culprit": active[0]}
