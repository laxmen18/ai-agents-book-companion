def content_key(node: Node, gs: GraphState, deps) -> str:
    """Identifies the WORK, not the attempt. Two nodes with the same key
    would produce the same artifacts, so one may reuse the other's."""
    h = hashlib.sha256()
    h.update(node.tool.encode())
    h.update(canonical_json(node.args).encode())
    h.update(deps.tools.version(node.tool).encode())    # a tool change invalidates,
    for name in sorted(node.consumes):                  # and so does its model (7.4.2)
        h.update(gs.artifacts[name].sha256.encode())    # input CONTENT, not names
    return h.hexdigest()
