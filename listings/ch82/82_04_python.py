async def act(action: Action, approvals: Approvals, broker: CredentialBroker,
              ctx: RunContext) -> ActResult:
    plan = await action.tool.plan(action.args)                 # preview, read-only
    req = approvals.request(headline=plan.effect_summary(),
                            unusual=plan.unusual_flags(),        # e.g. touches >1 region
                            evidence=plan.diff_ref, plan_hash=plan.hash,
                            approver_role=action.required_approver)
    decision = await req.wait()
    if not decision.approved:
        return ActResult.denied(decision.reason)
    cred = broker.token_for(ctx, action, action.resource)   # section 64.4: minutes
    replan = await action.tool.plan(action.args, credential=cred)
    if replan.hash != plan.hash:
        return ActResult.aborted("the world changed since approval; re-plan")
    result = await action.tool.apply(replan, credential=cred)
    return await verify_post_state(action, result, ctx, deadline_s=300)
