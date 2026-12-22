# assembler.py, after
def _pinned_section(self, state, budget) -> list[Pin]:
    constraints = [p for p in state.pinned.all() if p.kind == "constraint"]
    c_tokens = sum(p.tokens for p in constraints)
    if c_tokens > budget.constraints:
        raise ContextConfigError(
            f"constraint pins need {c_tokens} tokens, budget {budget.constraints}")
    notes = sorted((p for p in state.pinned.all() if p.kind == "note"),
                   key=lambda p: p.last_referenced_step, reverse=True)
    kept, used = [], 0
    for p in notes:
        if used + p.tokens <= budget.notes:
            kept.append(p); used += p.tokens
        else:
            self.trace_drop(p, reason="budget")
            self.trace_event("pin.evicted", pin_id=p.item_id, kind=p.kind)
    return constraints + kept
