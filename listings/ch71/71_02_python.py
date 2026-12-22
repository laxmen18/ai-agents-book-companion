def assemble_with_trace(assembler, state, budget, tracer) -> AssembledContext:
    with tracer.span("context", "context.assemble", step=state.step) as sp:
        ctx = assembler.assemble(state, budget)
        sp.attributes.update({
            "budget_tokens": budget,
            "total_tokens": ctx.total_tokens,
            "sections": {s.name: s.tokens for s in ctx.sections},
            "included": [(i.item_id, i.kind, i.tokens) for i in ctx.items],
            "dropped": [(d.item_id, d.kind, d.tokens, d.reason)
                        for d in ctx.dropped],
            "pinned_ids": [p.item_id for p in ctx.pinned],
            "compacted": ctx.compaction is not None,
            "prefix_hash": ctx.cacheable_prefix_hash,   # section 30.7.3
        })
        if ctx.compaction is not None:
            sp.event("compaction.triggered",
                     before_tokens=ctx.compaction.before,
                     after_tokens=ctx.compaction.after,
                     summarised_ids=ctx.compaction.summarised_ids)
        return ctx
