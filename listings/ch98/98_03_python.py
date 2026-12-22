async def execute_tools(ctx: RunContext, calls: list[ToolCall]) -> ToolPhase:
    committed: list[ToolResult] = []
    for wave in waves(calls, ctx.tools):                            # §41.2
        decisions = [ctx.policy.decide(c, ctx.call_ctx, ctx.policy_state)
                     for c in wave]
        # An ASK anywhere in the wave stops the wave before any call runs:
        # approving one call of a wave must not have raced its siblings.
        asks = [c for c, d in zip(wave, decisions) if d.kind == "ask"]
        if asks:
            return ToolPhase.suspend(committed, approval_for=asks, rest=calls)
        runnable = [(c, d) for c, d in zip(wave, decisions) if d.kind == "allow"]
        denied = [denied_observation(c, d) for c, d in zip(wave, decisions)
                  if d.kind == "deny"]
        results = await gather_cancellable(
            [run_one(ctx, c, d) for c, d in runnable], scope=ctx.scope)   # §41.4
        committed += results + denied
        await ctx.checkpoint_effects(results)                       # §39.3.1
    return ToolPhase.done(committed)

async def run_one(ctx: RunContext, call: ToolCall, d: Decision) -> ToolResult:
    spec = ctx.tools.spec(call.name, ctx.config.tool_version(call.name))
    if spec.effect.klass != Effect.READ:
        rec = await ctx.record_intent(call, spec)                   # intent first (§39.3.1)
        if rec.status == "ok":                                      # done before a crash
            return await ctx.recorded_result(rec)
    grant = await ctx.broker.grant(ctx.state.principal, spec, ctx.state.run_id,
                                   ttl_s=spec.max_duration_s + 30)
    result = await ctx.tools.execute(call, grant, ctx.call_ctx)
    return result.with_policy(d.rule_id, ctx.policy.bundle_version)
