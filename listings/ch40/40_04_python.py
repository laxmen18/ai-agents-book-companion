def run_node(node: Node, gs: GraphState, deps) -> Outcome:
    inputs = {name: deps.artifacts.fetch(gs.artifacts[name])
              for name in node.consumes}
    inputs |= feedback(node, gs, deps)       # ${name?}: the last pass's value (40.2)
    call = node_call(node, gs, bind(node.args, inputs))
    key = None
    if deps.tools.effect_class(node.tool) != Effect.READ:
        key = idempotency_key(gs.run_id, call)       # section 20.3: same on a retry
    observation = deps.tools.execute(call, deps.capability, idempotency_key=key)
    if observation.startswith("ERROR"):
        return Outcome.fail(node.id, observation)
    result = parse_result(observation)

    produced, values = {}, {}
    for spec in node.produces:
        value = extract(result, spec.name)
        if spec.schema and not validates(value, spec.schema):
            # A node that declared an artifact and produced something else
            # is a failure, not a success with a surprise. Downstream nodes
            # declared a dependency on the DECLARED shape.
            return Outcome.fail(node.id,
                                f"artifact {spec.name} does not match its schema")
        values[spec.name] = value
        produced[spec.name] = deps.artifacts.put(gs.run_id, spec.name, value)

    ok, why = satisfies(node.done_when, {**inputs, **_fields(result), **values}, deps)
    if not ok:                                               # section 32.3
        return Outcome.fail(node.id, f"completion criterion not met: {why}")
    return Outcome.done(node.id, artifacts=produced,
                        cost_usd=cost_of(result, node.est_cost_usd),
                        mutation=deps.expand(node, values) if deps.expand else None)
