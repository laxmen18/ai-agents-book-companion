def evaluate(call: ToolCall, ctx: PolicyContext, policy: Policy) -> Decision:
    for rule in policy.rules:                    # first match wins
        if matches(rule.when, call, ctx):
            ctx.audit.record_rule(rule.id, policy.version, call)
            return Decision.from_spec(rule.then, rule_id=rule.id)
    return Decision.deny("no rule matched")      # closed by default
