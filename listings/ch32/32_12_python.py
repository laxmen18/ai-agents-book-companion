def over_decomposed(g: TaskGraph) -> bool:
    work = sum(n.est_steps for n in g.primitives())
    overhead = len(g.nodes) * OVERHEAD_STEPS_PER_NODE      # ~1.0, fitted
    return overhead > work * 1.5
