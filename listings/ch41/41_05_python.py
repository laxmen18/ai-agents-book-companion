async def run_wave(wave: list[ToolCall], ctx: StepContext, scope: CancelScope,
                   policy: WavePolicy) -> list[ToolResult]:
    branches = [Branch(ctx.shared) for _ in wave]                       # 41.5
    failed = None
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(execute_one(c, ctx, scope, policy, b))
                     for c, b in zip(wave, branches)]
    except* WaveFailed as group:                 # ALL_OR_NOTHING: siblings were cancelled
        failed = _leaf(group).result
    if failed is not None:                       # the error only, and nothing merges
        return [failed if c is failed.call else
                ToolResult.skipped(c, "a call it was grouped with failed") for c in wave]
    results = [t.result() for t in tasks]        # emission order, section 41.2.2
    merge([b for b, r in zip(branches, results) if r.ok],
          ctx.shared, ctx.resolve)               # only successful branches merge
    return results
