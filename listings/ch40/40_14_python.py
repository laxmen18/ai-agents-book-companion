def spawn_child(node: Node, gs: GraphState, deps) -> None:
    """Create the child run, under the id the parent has already recorded.
    The parent then waits for an event, not for a function to return."""
    a = node.args
    deps.runtime.create_run(
        run_id=gs.children[node.id], task=node.goal,
        parent_run_id=gs.run_id, parent_node_id=node.id,
        capability=deps.capability.narrow(              # section 23.2.2
            tools=set(a["tools"]) if "tools" in a else None,
            resources=set(a["resources"]) if "resources" in a else None,
            ttl=a.get("deadline_s")),
        budget_share=float(a.get("budget_share", 0.25)))    # section 18.3
