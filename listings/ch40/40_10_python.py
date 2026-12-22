def apply_mutation(gs: GraphState, g: TaskGraph, m: GraphMutation) -> None:
    """Mutations are validated, then applied whole or not at all. They are
    also EVENTS: the caller records `m` in the transition that applied it,
    so a replayed run rebuilds the same graph (section 39.3.2)."""
    new = {n.id for n in m.nodes}
    doomed = g.descendants(m.root) if m.kind == "replace_subtree" else set()
    if doomed & gs.in_flight:
        raise MutationConflict(sorted(doomed & gs.in_flight))
    kept = set(g.nodes) - doomed
    if len(new) < len(m.nodes) or new & kept:
        raise DuplicateNode(sorted(new & kept) or "twice in one mutation")
    for node in m.nodes:
        if node.parent not in kept | new:
            raise DanglingDependency(f"{node.id}: parent {node.parent}")
        if any(d not in kept | new for d in node.depends_on):
            raise DanglingDependency(node.id)
        # A new node may depend on something already DONE: the artifact
        # is what it gets, and that is usually what you want.
    for nid in kept:
        if any(d in doomed and d not in new for d in g.nodes[nid].depends_on):
            raise DanglingDependency(f"{nid} waits for a node being replaced")

    for nid in doomed:                  # what the replaced nodes did is no
        del g.nodes[nid]                # longer part of the plan
        g.loops.pop(nid, None)
        for record in (gs.done, gs.failed, gs.skipped):
            record.discard(nid)
        gs.attempts.pop(nid, None)
        gs.rounds.pop(nid, None)
    for node in m.nodes:
        g.add(node)
