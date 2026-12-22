def needle_sweep(model: str, haystack: str, needle: str, question: str,
                 positions: list[float], n: int = 20) -> dict[float, float]:
    """Accuracy as a function of where the answer sits. The only version
    of this finding that should influence your design is your own."""
    out = {}
    for pos in positions:
        cut = int(len(haystack) * pos)
        ctx = haystack[:cut] + "\n" + needle + "\n" + haystack[cut:]
        hits = sum(answers_correctly(ask(ctx + "\n" + question, model=model))
                   for _ in range(n))
        out[pos] = hits / n
    return out
