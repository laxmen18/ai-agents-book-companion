async def assemble(ctx: RunContext, memory: MemoryPlane, tools: ToolPlane) -> Assembled:
    cfg, rs = ctx.config, ctx.state
    session = await memory.session(rs.session_id) if cfg.sessions else None
    recalled = (await memory.recall(rs.principal, cfg.product, rs.goal, k=cfg.memory_k)
                if cfg.memory else [])
    retrieved = await prefetch_for_step(ctx, memory)      # only if the plan asks (§48.5)
    assembler = ASSEMBLERS[rs.assembler_version]          # pinned per run
    out = assembler.assemble(
        rs, window=ctx.model_window,
        sources=Sources(session=session, memories=recalled, passages=retrieved,
                        tools=ctx.tool_definitions, pinned=rs.pinned,
                        notes=ctx.notes,                  # budget warnings, staleness
                        history=ctx.messages, instructions=cfg.instructions),
        drop_tags=missing_permissions(rs.principal, ctx.capability))   # §99.4.1
    ctx.sink.emit(context_span(out, ctx.call_ctx))        # §71.1.1: segment tokens,
    return out                                            # prefix hash, dropped items
