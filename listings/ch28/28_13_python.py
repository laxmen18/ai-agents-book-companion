def select(scored: list[tuple[float, MemoryRecord]], budget_tokens: int):
    out, used = [], 0
    for s, m in sorted(scored, key=lambda r: -r[0]):
        cost = m.token_estimate
        if s < MIN_USEFUL_SCORE:
            break                        # below this, stop entirely
        if used + cost > budget_tokens:
            continue                     # skip, do not stop: a short
        out.append(m)                    # high-value memory may follow
        used += cost
    return out
