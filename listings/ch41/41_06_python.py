async def execute_one(call: ToolCall, ctx: StepContext, scope: CancelScope,
                      policy: WavePolicy, branch: Branch) -> ToolResult:
    BRANCH.set(branch)                           # this task's view of shared state (41.5)
    mine = scope.child(ctx.tools.deadline(call))
    try:
        mine.check()
        if not is_read(call, ctx.tools):
            result = await execute_effectful(call, ctx, mine)           # 41.4.1
        elif not ctx.tools.cancellable(call.name):
            result = await execute_uncancellable(call, ctx, mine)       # 41.4.3
        else:
            result = ToolResult.of(call, await mine.run(
                in_thread(ctx, ctx.tools.execute, call, ctx.capability)))
    except Cancelled:
        scope.check()                            # the STEP was cancelled: let it go up
        result = ToolResult.failed(call, "it did not answer before its own deadline")
    except Exception as e:
        result = ToolResult.failed(call, e)      # a value, not an exception
    if not result.ok and policy is WavePolicy.ALL_OR_NOTHING:
        raise WaveFailed(result)                 # let the group cancel siblings
    return result
