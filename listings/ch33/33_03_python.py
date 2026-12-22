def astar(start, successors, h, is_goal, max_expansions: int):
    frontier = [(h(start), 0.0, start, [])]        # (f, g, node, path)
    seen: dict[str, float] = {}
    for _ in range(max_expansions):
        if not frontier:
            return None
        f, g, node, path = heapq.heappop(frontier)
        if is_goal(node):
            return path + [node]
        key = node.signature()                     # section 33.1.1's option B or C
        if key in seen and seen[key] <= g:
            continue                               # a cheaper path already found
        seen[key] = g
        for child, step_cost in successors(node):  # each of these is a model call
            g2 = g + step_cost
            heapq.heappush(frontier, (g2 + h(child), g2, child, path + [node]))
    return None                                    # budget exhausted
