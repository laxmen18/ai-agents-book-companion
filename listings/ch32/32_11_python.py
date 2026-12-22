def _repair(self, g: TaskGraph, problems: list[Problem], budget) -> TaskGraph:
    """One round. A loop here spends the budget on a plan that may be
    impossible; section 15.4.3's damping argument, at plan time."""
    patch = parse_json(ask(
        REPAIR_PROMPT, model=self.model,
        plan=g.to_json(),
        problems=[p.render() for p in problems],
        note=("Fix only what is listed. Do not restructure the plan. "
              "If a problem cannot be fixed, say so and leave it.")
    ).message.content)

    fixed = g.copy()
    try:
        for change in patch["changes"]:
            if change["op"] == "add":
                fixed.add(Node(**change["node"]))
            elif change["op"] == "modify":
                fixed.nodes[change["id"]] = replace(fixed.nodes[change["id"]],
                                                    **change["fields"])
            elif change["op"] == "remove":
                fixed.remove_subtree(change["id"])
    except (KeyError, TypeError, ValueError):
        g.unresolved = problems             # a patch that does not apply
        return g                            # changes nothing

    remaining = verify_plan(fixed, self.registry, budget)
    if remaining:
        # Surface, do not loop. The caller decides: execute with known
        # gaps, escalate, or abandon.
        fixed.unresolved = remaining
    return fixed
