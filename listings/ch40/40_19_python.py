def reconcile_graph(gs: GraphState, g: TaskGraph, deps) -> None:
    for node_id in list(gs.in_flight):
        node = g.nodes[node_id]
        if node.tool == SUBAGENT:
            spawn_child(node, gs, deps)                    # a no-op if it exists;
            continue                                       # the child knows the rest
        effect = deps.tools.effect_class(node.tool)
        if effect == Effect.READ:
            gs.reset_to_ready(node_id)                     # harmless; redo
        elif deps.tools.has_verify(node.tool):
            settle_verified(node, gs, deps)                # ask the far side
        elif deps.tools.is_idempotent(node.tool):
            gs.reset_to_ready(node_id)                     # same key; the far side dedups
        else:
            gs.mark_needs_human(node_id, "in flight at crash, cannot verify")
