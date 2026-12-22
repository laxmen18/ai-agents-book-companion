class DurableKernel:
    """Advances one run by one transition, durably. About 380 lines in the
    companion repository with its reducer and reconciliation; the structure
    is here."""

    def __init__(self, store: StateStore, tools: ToolPlane,
                 gateway: ModelGateway, policy: PolicyEngine, cfg):
        self.store, self.tools, self.gateway = store, tools, gateway
        self.policy, self.cfg = policy, cfg

    def advance(self, ctx: RunContext) -> RunContext:
        rs = ctx.state
        event = self._next_event(ctx)

        # The transition itself is pure: section 18.2.2's replay property.
        new_state, emitted = step_and_emit(rs, event, ctx)

        # One transaction: events, run row, and any effect records together.
        # Partial application of a transition is the one thing that would
        # make replay unsound.
        with self.store.transaction() as tx:
            tx.append_events(rs.run_id, emitted)
            tx.update_run_row(new_state, expected_seq=rs.seq, lease=ctx.lease)
            for rec in new_effects(rs, new_state):
                tx.upsert_effect(rec)                   # the dedup constraint
        ctx.state = new_state
        maybe_snapshot(self.store, new_state, every=self.cfg.snapshot_every)
        return ctx

    def _next_event(self, ctx: RunContext) -> Event:
        """Produce the event the machine is waiting for. This is where all
        the nondeterminism and all the I/O live."""
        rs = ctx.state
        match rs.machine:
            case S.START:
                return Event.start(rs.goal)

            case S.AWAITING_MODEL:
                ctx.assembled = ASSEMBLER.assemble(
                    MachineView(rs, ctx.messages), window=self.cfg.window)  # 30.9
                try:
                    completion = self.gateway.complete(
                        Request(messages=ctx.assembled.messages,
                                tools=self.tools.definitions(ctx.capability),
                                effort=effort_for(rs, "step")),   # section 36.5
                        ctx.capability)
                except RateLimited as exc:
                    return Event.rate_limited(exc)
                return Event.completion(completion)

            case S.EXECUTING_TOOLS:
                # Approval was settled before this state was entered: step()
                # asked ctx.needs_approval for the whole batch (18.2.3).
                results = []
                for call in rs.pending_calls:
                    if call_fingerprint(call) in rs.seen_calls:   # section 11.6.2
                        results.append(repeat_observation(call, rs))
                        continue
                    decision = self.policy.check(rs, Action.tool(call))
                    if decision is Decision.DENY:
                        results.append(denied_observation(call))
                        continue
                    results.append(self._effectful(ctx, call))  # section 39.3.1
                return Event.tool_results(rs, results)

            case S.BACKING_OFF:
                return Event.timer()

            case S.AWAITING_APPROVAL:
                # The scheduler does not claim a suspended run until its
                # trigger has fired, so there is a decision to read.
                return Event.decision(self.policy.decision(rs.resume.key))

        raise UnreachableMachineState(rs.machine)
