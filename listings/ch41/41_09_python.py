async def execute_effectful(call: ToolCall, ctx, scope: CancelScope) -> ToolResult:
    scope.check()                                   # cheap to cancel here
    rec = ctx.ledger.intent(call)                   # section 39.3.1, write 1
    observation = await shielded(                   # cancellation DEFERRED
        ctx.ledger.commit(rec, call))               # the effect, then write 2
    scope.check()                                   # now it may fire
    return ToolResult.of(call, observation)
