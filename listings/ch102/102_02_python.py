def resume_trace(ctx: RunContext, tracer) -> TraceContext:
    rs = ctx.state
    parent = TraceContext(trace_id=rs.trace_id, span_id=rs.last_step_span_id)
    span = tracer.start_span("run.resume", parent=parent,
                             links=[Link(rs.suspend_span_id,
                                         {"waited_on": rs.resume.kind,
                                          "waited_s": rs.suspended_for()})],
                             attributes={"worker": ctx.lease.worker_id,
                                         "reclaims": rs.reclaims})
    return span.context
