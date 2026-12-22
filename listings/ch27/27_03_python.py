def should_compact(rs, cfg) -> str | None:
    if rs.tokens_in > cfg.window * 0.60 and rs.at_subtask_boundary:
        return "boundary"                 # the good one
    if rs.tokens_in > cfg.window * 0.80:
        return "token_pressure"           # the necessary one
    if rs.step - rs.last_compaction > cfg.max_steps_between:
        return "step_count"               # the backstop
    return None
