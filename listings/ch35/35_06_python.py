def critical_path(g: TaskGraph) -> tuple[list[str], float]:
    """Longest path by estimated duration. Its length is the floor on how
    long the plan can take no matter how many workers you add."""
    order = topological_order(g)
    longest: dict[str, float] = {}
    via: dict[str, str | None] = {}
    for nid in order:
        n = g.nodes[nid]
        best, best_pred = 0.0, None
        for dep in n.depends_on:
            if longest[dep] > best:
                best, best_pred = longest[dep], dep
        longest[nid] = best + n.est_duration_s
        via[nid] = best_pred
    end = max(longest, key=longest.get)
    path, cur = [], end
    while cur is not None:
        path.append(cur)
        cur = via[cur]
    return list(reversed(path)), longest[end]
