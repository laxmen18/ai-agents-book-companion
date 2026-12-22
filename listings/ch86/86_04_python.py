def conservation(run: RunResult, source_count: int) -> list[str]:
    states = Counter(item.final_state for item in run.items)   # matched, adjusted, review
    total = sum(states.values())
    problems = []
    if total != source_count:
        problems.append(f"{source_count} inputs but {total} outcomes")
    dupes = [k for k, n in Counter(i.key for i in run.items).items() if n > 1]
    if dupes:
        problems.append(f"{len(dupes)} items processed more than once")
    return problems
