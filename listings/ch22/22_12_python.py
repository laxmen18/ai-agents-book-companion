@dataclass
class SelectionCase:
    prompt: str
    correct_tool: str

def selection_report(cases, retriever, agent_factory, n: int = 10) -> dict:
    called, retrieved, total = Counter(), Counter(), Counter()
    confusion: dict[str, Counter] = defaultdict(Counter)

    for case in cases:
        for _ in range(n):
            visible = {t.name for t in retriever.for_task(case.prompt)}
            retrieved[case.correct_tool] += case.correct_tool in visible
            result = agent_factory(visible).run(case.prompt)
            first = next((s.name for s in result.trace.spans
                          if s.kind == "tool"), None)
            confusion[case.correct_tool][first or "(none)"] += 1
            called[case.correct_tool] += (first == case.correct_tool)
            total[case.correct_tool] += 1

    return {
        "accuracy": sum(called.values()) / sum(total.values()),
        "recall_at_k": sum(retrieved.values()) / sum(total.values()),
        # sorted worst-first: this is the work list
        "per_tool": sorted(((t, called[t] / total[t]) for t in total),
                           key=lambda r: r[1]),
        "confusion": {k: dict(v) for k, v in confusion.items()},
    }
