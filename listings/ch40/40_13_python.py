def child_run_id(node: Node, gs: GraphState) -> str:
    """Derived, not generated: the parent, the node, the round and the
    attempt. The parent's checkpoint can name the child before the child
    exists, creating it twice is creating it once, and a retry of a failed
    child is a new child."""
    return f"{gs.run_id}.{node.id}.{gs.rounds.get(node.id, 0)}.{gs.attempts.get(node.id, 0)}"
