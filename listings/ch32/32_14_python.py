def _is_restatement(subtasks: list[str], node: Node) -> bool:
    if len(subtasks) == 1:
        return similarity(subtasks[0], node.goal) > 0.85
    joined = " ".join(subtasks)
    return similarity(joined, node.goal) > 0.9 and len(joined) < len(node.goal) * 1.6
