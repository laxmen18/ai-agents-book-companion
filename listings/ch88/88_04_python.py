handler = RefundWorkflow(timeout=30).run(ticket="t_88213")
async for ev in handler.stream_events():
    if isinstance(ev, NeedsApproval):
        answer = await ask_a_person(ev.call)
        handler.ctx.send_event(HumanDecision(call=ev.call, answer=answer))
result = await handler
