def should_stop(rs: StepSignals, cfg) -> str | None:
    if rs.budget_exceeded():
        return "budget"                          # always
    if rs.verified_complete():
        return "verified"                        # the good one
    if rs.steps_since_new_information() >= cfg.stall_limit:
        return "stalled: no new information in %d steps" % cfg.stall_limit
    if rs.repeats >= 3:
        return "loop"                            # section 11.6.2
    return None
