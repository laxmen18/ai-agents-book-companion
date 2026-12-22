def reconcile_effects(ctx: RunContext, store) -> None:
    for rec in ctx.state.effects:
        if rec.status in ("ok", "failed"):
            continue                          # settled; nothing to do

        # status == 'intent': we wrote the intent and then stopped. The
        # effect MAY have happened. This is section 24.1's AMBIGUOUS class,
        # persisted across a crash.
        cls = rec.effect_class
        if cls == Effect.READ:
            rec.status = "failed"             # harmless; it will be redone
        elif ctx.tools.has_verify(rec.tool):
            outcome = ctx.tools.verify(rec)   # ask the far side
            rec.status = "ok" if outcome.found else "failed"
        elif ctx.tools.is_idempotent(rec.tool):
            rec.status = "unknown"            # safe to retry with the key
        else:
            # Destructive, no verify, not idempotent. Nothing can decide
            # this. It does not get guessed.
            ctx.state.status = RunStatus.SUSPENDED
            ctx.state.resume = Resume.human(
                reason=f"unresolved effect: {rec.tool} at step {rec.step} "
                       f"may or may not have completed")
            return
    store.checkpoint(ctx.state, ctx.lease)
