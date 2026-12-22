def process_metrics(tr: RunTrace) -> ProcessMetrics:
    calls = tr.tool_calls
    keys = [(c.name, canonical_json(c.args)) for c in calls]
    seen, redundant = set(), 0
    for key, c in zip(keys, calls):
        if key in seen and not c.tool.spec.volatile:
            redundant += 1
        seen.add(key)

    errored = any(c.error for c in calls)
    states = [s.content_key for s in tr.steps]
    loop = any(states[i] == states[j]
               for i in range(len(states))
               for j in range(i + 2, min(i + 8, len(states))))

    return ProcessMetrics(
        steps=len(tr.steps),
        redundant_rate=redundant / max(len(calls), 1),
        hit_error=errored,
        recovered=errored and tr.success,
        loop=loop,
        abandoned=tr.terminal is None or
                  (not tr.success and tr.terminal != "escalated"))
