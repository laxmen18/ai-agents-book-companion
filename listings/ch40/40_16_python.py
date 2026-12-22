def outcome_from_child(node: Node, child, gs: GraphState, deps) -> Outcome:
    """The parent sees only what the child hands back: one value per
    artifact the node declared, taken from the child's answer."""
    if not child.completed:
        return Outcome.fail(node.id, f"child run {child.run_id}: {child.failure_reason}")
    result = parse_result(child.answer or "")
    produced = {}
    for spec in node.produces:
        value = extract(result, spec.name)
        if spec.schema and not validates(value, spec.schema):
            return Outcome.fail(node.id, f"child run {child.run_id}: artifact "
                                         f"{spec.name} does not match its schema")
        produced[spec.name] = deps.artifacts.put(gs.run_id, spec.name, value)
    return Outcome.done(node.id, artifacts=produced, cost_usd=child.cost_usd)
