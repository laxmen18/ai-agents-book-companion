@dataclass
class BrowserRun:
    """The working state of one browser task. `state` is the durable run of
    section 39.2; the rest is rebuilt when the run resumes."""
    state: RunState
    cfg: BrowserAgentConfig
    model: ModelGateway
    history: ActionHistory              # what was tried, and what it did (56.3)
    ledger: EffectLedger                # what has been committed in the world (24.4)

    def request_approval(self, gate: Approval, evidence: bytes) -> ApprovalDecision: ...


def run_task(task: BrowserTask, ctx: BrowserRun, deps) -> Outcome:
    flow = deps.flows.identify(task) or FlowState.freeform(task)
    obs = deps.browser.observe(screenshot=flow.needs_vision)

    while (stop := should_stop(ctx.history, flow, ctx)) is None:
        pos = check_position(flow, obs)                        # section 56.2.1
        if not pos.ok:
            obs = deps.recover.attempt(pos, flow, ctx)         # section 56.2.2
            continue

        plan = deps.model.next_action(task, flow, obs, ctx.history)

        if gate := needs_approval(obs.node(plan.target), obs, flow, ctx):
            decision = ctx.request_approval(gate, evidence=obs.screenshot())
            if not decision.approved:
                return Outcome.declined(gate, flow)            # section 56.5

        before = obs
        result = deps.browser.perform(plan.action, expect=plan.expect)
        obs = deps.browser.observe(screenshot=flow.needs_vision)

        v = verify(plan.action, plan.expect, before, obs, ctx)  # section 56.1
        ctx.history.record(plan, result, v)
        if v.no_effect or v.unexpected:
            continue                       # the model sees the diff and adapts
        flow = deps.flows.advance(flow, obs)

    return Outcome.escalate(stop, flow, ctx.ledger.summary())   # section 56.2.3
