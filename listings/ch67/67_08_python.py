@dataclass(frozen=True)
class DecisionPoint:
    trigger: str                  # a predicate over the trace, e.g. "first retrieval"
    acceptable: frozenset[str]    # tool names that are a right choice here
    note: str                     # why, for the reviewer who disagrees later

def selection_accuracy(traces, points_by_task) -> dict[str, float]:
    hits, totals = Counter(), Counter()
    for tr in traces:
        for dp in points_by_task[tr.task_id]:
            call = tr.first_call_matching(dp.trigger)
            if call is None:
                continue
            totals[call.name] += 1
            hits[call.name] += call.name in dp.acceptable
    return {name: hits[name] / totals[name] for name in totals}
