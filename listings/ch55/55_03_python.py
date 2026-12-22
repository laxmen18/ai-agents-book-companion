def compress(tree: A11yTree, viewport: Rect, budget: int = 2000) -> Observation:
    nodes = [n for n in tree.walk()
             if n.is_interactive or n.has_text or n.is_landmark]

    # 1. Drop nodes that cannot be acted on and carry no information.
    nodes = [n for n in nodes if n.role != "generic" or n.name]

    # 2. Collapse container chains: a div wrapping a div wrapping a button
    #    is one thing.
    nodes = collapse_single_child_chains(nodes)

    # 3. Rank by actionability and proximity to the viewport.
    for n in nodes:
        n.score = (3.0 if n.is_interactive else 1.0) \
                * (2.0 if intersects(n.rect, viewport) else 0.6) \
                * (1.5 if n.state_is_notable() else 1.0)

    # 4. Spend the budget, keeping structure: a kept node keeps its
    #    landmark ancestors so the agent knows where it is.
    kept = spend(nodes, budget, keep_ancestors=True)
    return Observation(render(kept), omitted=len(nodes) - len(kept))
