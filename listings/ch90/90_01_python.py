async def call_maybe_long(call: ToolCall, ctx: RunContext, src: McpToolSource) -> Step:
    resp = await src.session.call_tool(call.name.split(".", 1)[1], call.arguments)
    if resp.result_type != "task":                       # the server chose to answer now
        return Step.result(src.to_result(resp))
    ctx.state.effects.record_intent(call, external_ref=resp.task_id)   # section 24.4
    return Step.suspend(Resume(
        kind="external_task", ref=resp.task_id, source=src.session.server_id,
        poll_every_s=(resp.poll_interval_ms or 30_000) / 1000,
        deadline=time.time() + MAX_TASK_WAIT_S))      # the run's ceiling on waiting

async def on_task_update(run: RunState, update: TaskUpdate, src: McpToolSource):
    match update.status:
        case "completed":
            return resume_with(run, src.to_result(update.result))    # tasks/get carries it
        case "input_required":
            return route_to_human(run, update.input_requests)   # answered by tasks/update
        case "failed" | "cancelled":
            return resume_with(run, ToolResult.error(update.reason, retryable=False))
