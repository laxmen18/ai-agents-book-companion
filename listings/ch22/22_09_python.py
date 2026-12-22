def frequent_sequences(traces, n: int = 3, floor: float = 0.4):
    """Tool n-grams that appear in at least `floor` of runs. Each is a
    candidate for a composite tool or a deterministic workflow."""
    counts = Counter()
    for tr in traces:
        calls = [s.name for s in tr.spans if s.kind == "tool"]
        counts.update(set(tuple(calls[i:i + n]) for i in range(len(calls) - n + 1)))
    return [(seq, c / len(traces)) for seq, c in counts.items()
            if c / len(traces) >= floor]
