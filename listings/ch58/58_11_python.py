def merge_plans(partials: list[TaskGraph]) -> tuple[TaskGraph, list[Conflict]]:
    merged, conflicts = TaskGraph.empty(), []
    for p in partials:
        for node in p.nodes.values():
            if (existing := merged.node_producing(node.produces)) is not None:
                conflicts.append(Conflict.duplicate(existing, node))
                continue
            merged.add(node)
    # Ordering conflicts: A requires X before Y, B requires Y before X.
    conflicts += detect_cycles(merged)
    return merged, conflicts
