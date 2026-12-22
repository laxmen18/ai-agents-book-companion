def first_divergence(tree: CausalTree) -> Node | None:
    for node in tree.causal_order():
        if node.result is None:
            continue
        if not node.result.schema_valid:          return node
        if node.expectation and not node.met:     return node
        if node.result.failed and node.critical:  return node
    return None
