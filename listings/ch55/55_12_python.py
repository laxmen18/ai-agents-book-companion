def act_and_settle(action: Action, expect: Expectation | None,
                   ctx, timeout_s: float = 10.0) -> ActionResult:
    before = ctx.page_signature()
    result = ctx.driver.perform(action)

    if expect is not None:
        ok = ctx.driver.wait_for(expect, timeout_s)     # the good path: poll until it holds
        return result.with_settle(SettleReason.EXPECTATION if ok
                                  else SettleReason.TIMEOUT)

    # No stated expectation: fall back to heuristics, then check that
    # ANYTHING changed at all.
    ctx.driver.wait_for_mutations_quiet(quiet_ms=350, timeout_s=timeout_s)
    ctx.driver.wait_for_network_quiet(quiet_ms=500, timeout_s=2.0)
    if ctx.page_signature() == before:
        return result.with_settle(SettleReason.NOTHING_CHANGED)
    return result.with_settle(SettleReason.QUIESCED)
