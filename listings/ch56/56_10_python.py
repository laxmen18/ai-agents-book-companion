def needs_approval(node: UiNode, obs: Observation, flow: FlowState,
                   ctx) -> Approval | None:
    if flow.step in flow.committing_steps:                 # exact, when known
        return Approval.required(flow.commit_description)
    if CONSEQUENTIAL_PATTERNS.search(node.name or ""):     # cheap
        return Approval.required(f"'{node.name}' appears to be consequential")
    if node.is_state_changing and ctx.cfg.classify_consequence:
        verdict = ctx.model.classify_consequence(node, obs.nearby_text(node))
        if verdict.consequential:
            return Approval.required(verdict.why)
    return None
