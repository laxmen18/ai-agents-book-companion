trace.record(step=state.step, kind="model", name=model, started_at=t0,
             duration_ms=dt,
             input_tokens=completion.input_tokens,
             attributes={
                 "ctx.segments": ctx.segment_tokens,       # the whole dict
                 "ctx.total": sum(ctx.segment_tokens.values()),
                 "ctx.dropped": len(ctx.dropped),
                 "ctx.prefix_hash": ctx.prefix_hash,       # section 30.7.2
                 "ctx.budget_step": state.step,
             })
