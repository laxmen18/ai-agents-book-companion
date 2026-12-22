def should_stop(ev: EvidenceState, ctx: RetrievalContext) -> Stop | None:
    if ev.sufficient:                     return Stop("sufficient")
    if ev.hops_without_new_evidence >= 1: return Stop("no new evidence")
    if ev.hops_without_gap_progress >= 2: return Stop("no progress")
    if ctx.budget.exhausted(Resource.RETRIEVALS): return Stop("budget")
    if ev.blocking_contradiction():       return Stop("contradiction")
    return None
