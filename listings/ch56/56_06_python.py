def should_stop(hist: ActionHistory, flow: FlowState, ctx) -> Stop | None:
    if hist.identical_repeats(at=flow.step) >= 3:
        return Stop("repeating an action that is not working")
    if ctx.step - flow.entered_at > ctx.cfg.max_steps_per_flow_step:
        return Stop(f"stuck at {flow.step}")
    if ctx.budget.exhausted(Resource.ACTIONS):
        return Stop("action budget")
    return None
