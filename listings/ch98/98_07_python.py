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
        if bad := check_invariants(rs):                             # §43.6: what was loaded
            raise CorruptState(rs.run_id, bad)                      # the worker repairs it
        if await self.store.cancel_requested(rs.run_id) and rs.machine not in (
                S.CANCELLING, *TERMINAL):
            event = Event.cancel()
        else:
            event = await self._next_event(ctx)
        new_state, emitted = transition(rs, event, ctx.config)      # pure (§18.2.2)
        if bad := check_invariants(new_state):                      # §43.6
            raise CorruptState(rs.run_id, bad)                      # never committed
        await self.store.checkpoint(new_state, emitted,
                                    effects=ctx.pending_effect_records(),
                                    enqueue=next_work(new_state, ctx.config),
                                    expected_seq=rs.seq, lease=ctx.lease)   # §98.6
        self.sink.emit(span_for_transition(rs, new_state, event, ctx))
        ctx.state = new_state
        ctx.messages += messages_for(emitted)           # what the model reads next
        return ctx

    async def _next_event(self, ctx: RunContext) -> Event:
        rs, cfg = ctx.state, ctx.config
        match rs.machine:
            case S.START | S.AWAITING_MODEL:
                if cfg.revalidate_after and suspended_for(rs) > cfg.revalidate_after:
                    ctx.add_note(stale_world_note(rs))              # §98.5.2
                assembled = await assemble(ctx, self.memory, self.tools)   # §100.5
                try:
                    ticket = await ctx.budget.reserve(
                        self.gateway.price(assembled.request))      # §98.4
                except BudgetExhausted as e:
                    return Event.budget_exhausted(e)
                try:
                    resp = await self.gateway.complete(
                        assembled.request, replace(ctx.call_ctx, budget_ticket=ticket.id))
                except GatewayError as e:                           # §97.2.2, §97.3
                    await ctx.budget.release(ticket)
                    return Event.from_gateway(e)        # pause, back off, or fail
                return Event.completion(resp, assembled.fingerprint, ctx.budget.last_settled)

            case S.EXECUTING_TOOLS:
                calls = rs.pending_calls
                if spawn := find_spawn(calls):
                    children = spawn_subtasks(ctx, spawn.specs)              # §98.3.2
                    await self.store.create_children(rs.run_id, children)
                    return Event.subtasks_started([c.run_id for c in children])
                phase = await execute_tools(ctx, calls)                      # §98.3.1
                if phase.needs_approval:
                    aid = await self.approvals.request(
                        approval_request(ctx, phase.approval_for))           # §101.4
                    return Event.approval_requested(aid, phase.committed)
                return Event.tool_results(phase.committed)

            case S.CANCELLING:
                pending = await in_flight_effects(ctx)
                if pending:
                    await request_cancellation(ctx, pending)                 # §98.5.1
                    return Event.still_cancelling([p.idempotency_key for p in pending])
                return Event.cancelled(await run_compensations(ctx))

            case s if s in SUSPENDED:
                return await resume_event(ctx, self.approvals, self.store)   # §98.5.2

        raise UnreachableMachineState(rs.machine)
