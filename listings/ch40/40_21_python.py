def restart(prev: TaskGraph, changes: dict[str, dict]) -> TaskGraph:
    """A restarted run is a NEW run over the changed graph. Nothing is
    marked reusable here: the executor asks the index as it reaches each
    node, when that node's inputs exist and its key can be computed."""
    g = prev.copy()
    for node_id, args in changes.items():
        g.nodes[node_id].args = {**g.nodes[node_id].args, **args}
    return g
