def advance(self, ctx):
    rel, rs = self.rel, ctx.state
    bad = check_invariants(rs, ctx.budget.max_input_tokens)         # 43.6
    if bad:
        raise CorruptState(rs.run_id, bad)      # the worker's last resort recovers it
    mode = rel.tick()
    if mode < Mode.FULL and rel.worst.get(rs.run_id, Mode.FULL) > mode:
        rel.worst[rs.run_id] = mode
        ctx.trace.note("degraded", mode=mode.name)
    if rel.read_only(self.store, rs.run_id):                        # 43.7
        reads = {n for n in ctx.capability.tools
                 if self.inner.tools.effect_class(n) == Effect.READ}
        ctx.capability = ctx.capability.narrow(tools=reads)
    if rs.machine is not S.AWAITING_MODEL:
        for rec in rs.effects:                  # the ledger says what is unsettled
            if rec.step == rs.step:
                (rel.unsettled.add if rec.status in ("intent", "unknown")
                 else rel.unsettled.discard)(rec.idempotency_key)
        try:
            return self.inner.advance(ctx)
        except Ambiguous as unknown:                                # 43.3.1
            return self._put_down(ctx, unknown)

    if rel.escalations is not None and out_of_ideas(ctx.messages) \
            and not _just_answered(self.store, rs):                 # 43.8
        return self._park(ctx, "three different approaches have failed")
    if rel.budgets is None:
        return self._turn(ctx)
    stack, want = rel.budgets.stack(rs), rel.budgets.estimate(ctx)  # 43.5
    held: dict[Resource, float] = {}
    for kind, amount in want.items():
        if not stack.reserve(kind, amount):
            for k, a in held.items():
                stack.settle(k, a, 0.0)
            return self._park(ctx, f"needs_budget: {kind.value}")
        held[kind] = amount
    before = Budgets.spent(rs)
    try:
        ctx = self._turn(ctx)
    finally:
        after = Budgets.spent(ctx.state)
        for kind, amount in held.items():
            stack.settle(kind, amount, after[kind] - before[kind])
    return ctx
