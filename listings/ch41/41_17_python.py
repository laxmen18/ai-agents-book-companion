async def execute_step(ctx: StepContext, calls: list[ToolCall],
                       scope: CancelScope) -> list[ToolResult]:
    done: dict[str, ToolResult] = {}
    halted, stop = False, None
    for wave in waves(calls, ctx.tools):                       # 41.2.1
        if halted and not all(is_read(c, ctx.tools) for c in wave):
            for c in wave:                                     # 41.2.3: no writes after a failure
                done[c.id] = ToolResult.skipped(c, "an earlier call in this turn failed")
            continue
        try:
            scope.check()
            results = await run_wave(wave, ctx, scope,         # 41.3
                                     policy_for(wave, ctx.tools))
        except* Cancelled as group:
            stop = _leaf(group)
        if stop is not None:
            stop.finished = list(done.values())                # 41.4.2: what was done
            raise stop                                         # goes up with the reason
        done.update((r.call.id, r) for r in results)
        halted = halted or any(not r.ok for r in results)
    return [done[c.id] for c in calls]                         # emission order, 41.2.2
