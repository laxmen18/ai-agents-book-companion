def _put_down(self, ctx, unknown: Ambiguous):
    """An effect whose outcome nobody knows is exactly what a crash in
    the middle of an effect leaves behind: an intent in the ledger and
    a step that did not commit. So do on purpose what a crash does by
    accident. Stop here, give the run back, and let resumption's
    reconciliation (39.4) settle it: ask the far side, or repeat under
    the recorded key, or wait for a person."""
    ctx.trace.note("ambiguous_effect", tool=unknown.tool)
    if not unknown.settles_itself and not self.inner.tools.has_verify(unknown.tool):
        return self._park(ctx, f"unresolved effect: {unknown.tool} at step "
                               f"{ctx.state.step} may or may not have completed")
    wait = max(self.rel.backoff(2), self.rel.health.breaker(unknown.tool).retry_in())
    self.store.yield_run(ctx.state.run_id, ctx.lease.worker_id, not_before=wait)
    ctx.state.status = RunStatus.SUSPENDED
    return ctx
