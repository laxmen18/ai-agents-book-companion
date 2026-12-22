def merge(results: list[WorkerResult], policy: MergePolicy) -> Merged:
    by_key: dict[str, list[tuple[AgentId, Any, float]]] = defaultdict(list)
    for r in results:
        for k, v in r.value.model_dump().items():
            by_key[k].append((r.subtask_id, v, r.confidence))

    merged, conflicts = {}, []
    for k, entries in by_key.items():
        distinct = distinct_values(entries)
        if len(distinct) == 1:
            merged[k] = distinct[0]
        else:
            conflicts.append(Conflict(k, entries))
            merged[k] = policy.resolve(k, entries)     # NAMED policy
    return Merged(values=merged, conflicts=conflicts,
                  evidence=[c for r in results for c in r.evidence])
