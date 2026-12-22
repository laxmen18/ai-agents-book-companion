def verify_plan(g: TaskGraph, registry, budget) -> list[Problem]:
    problems: list[Problem] = []

    # 1. Structural. Free.
    problems += structural_checks(g)         # acyclic, parents exist,
                                             # every consumed artifact is produced

    # 2. Feasibility. Free: every primitive names a tool that exists,
    #    with arguments its schema accepts.
    for n in g.primitives():
        if n.tool not in registry:
            problems.append(Problem(n.id, "no such tool", n.tool))
        elif err := validate_args(registry[n.tool], n.args):
            problems.append(Problem(n.id, "arguments", err))

    # 3. Cost. Free.
    est = sum(n.est_cost_usd for n in g.primitives())
    if est > budget.max_usd:
        problems.append(Problem(g.root, "over budget",
                                f"{est:.2f} > {budget.max_usd:.2f}"))

    # 4. Section 32.7's detectors. Free.
    problems += [Problem(nid, "phantom", "produces nothing and nothing checks it")
                 for nid in phantoms(g)]
    if over_decomposed(g):
        problems.append(Problem(g.root, "over-decomposed",
                                f"{len(g.nodes)} nodes"))

    # 5. Completeness. One model call per compound node, and the only
    #    check here that is not free.
    for n in g.compounds():
        verdict = parse_json(ask(
            COMPLETENESS_PROMPT, goal=n.goal,
            subtasks=[c.goal for c in g.children(n.id)]).message.content)
        if verdict["missing"]:
            problems.append(Problem(n.id, "incomplete", verdict["missing"]))

    return problems
