def evaluate_with_shadow(call, ctx, live: Policy, shadow: Policy | None):
    decision = evaluate(call, ctx, live)
    if shadow is not None:
        s = evaluate(call, ctx.without_audit(), shadow)
        if s.kind != decision.kind:
            ctx.metrics.record_policy_diff(call.name, decision.rule_id,
                                           s.rule_id, decision.kind, s.kind)
    return decision
