class Kernel:
    def __init__(self, store: RunStore, gateway: ModelGateway, tools: ToolPlane,
                 memory: MemoryPlane, policy: PolicyEngine, broker: CredentialBroker,
                 approvals: ApprovalService, sink: TraceSink, configs: ConfigStore):
        self.store, self.gateway, self.tools = store, gateway, tools
        self.memory, self.policy, self.broker = memory, policy, broker
        self.approvals, self.sink, self.configs = approvals, sink, configs

    async def advance(self, ctx: RunContext) -> RunContext:
        """One durable transition. Called by the worker loop until the run
        suspends, terminates, or reaches max steps per claim."""
        rs = ctx.state
        if await self.store.cancel_requested(rs.run_id) and rs.machine not in (
                S.CANCELLING, *TERMINAL):
            event = Event.cancel()
        else:
            event = await self._next_event(ctx)
        new_state, emitted = transition(rs, event, ctx.config)      # pure (§18.2.2)
        violations = check_invariants(new_state)                    # §43.6
        if violations:
            new_state, emitted = fail_with(rs, violations)
        await self.store.checkpoint(new_state, emitted,
                                    effects=ctx.pending_effect_records(),
                                    enqueue=next_job(new_state, ctx.config),
                                    epoch=ctx.lease_epoch)          # §98.6
        self.sink.emit(span_for_transition(rs, new_state, event, ctx))
        ctx.state = new_state
        return ctx

    async def _next_event(self, ctx: RunContext) -> Event:
        rs, cfg = ctx.state, ctx.config
        match rs.machine:
            case S.START | S.AWAITING_MODEL:
                if cfg.revalidate_after and rs.suspended_for() > cfg.revalidate_after:
                    ctx.add_note(stale_world_note(rs))              # §98.5.2
                assembled = await assemble(ctx, self.memory, self.tools)   # §100.5
                try:
                    ticket = await ctx.budget.reserve(
                        self.gateway.price(assembled.request))      # §98.4
                except BudgetExhausted as e:
                    return Event.budget_exhausted(e)
                try:
                    resp = await self.gateway.complete(
                        assembled.request, ctx.call_ctx.with_ticket(ticket))
                except PauseRequested as p:
                    await ctx.budget.release(ticket)
                    return Event.model_paused(p.reason)
                return Event.completion(resp, assembled.fingerprint)

            case S.EXECUTING_TOOLS:
                calls = rs.pending_calls
                if spawn := find_spawn(calls):
                    children = spawn_subtasks(rs, spawn.specs, cfg)          # §98.3.2
                    await self.store.create_children(rs.run_id, children)
                    return Event.subtasks_started([c.run_id for c in children])
                phase = await execute_tools(ctx, calls)                      # §98.3.1
                if phase.needs_approval:
                    aid = await self.approvals.request(
                        approval_request(rs, phase.approval_for, cfg))       # §101.4
                    return Event.approval_requested(aid, phase.committed)
                return Event.tool_results(phase.committed)

            case S.CANCELLING:
                pending = await in_flight_effects(ctx)
                if pending:
                    await request_cancellation(ctx, pending)                 # §98.5.1
                    return Event.still_cancelling([p.idem_key for p in pending])
                return Event.cancelled(await run_compensations(ctx))

            case s if s in SUSPENDED:
                return await resume_event(ctx, self.approvals, self.store)   # §98.5.2

        raise UnreachableMachineState(rs.machine)
