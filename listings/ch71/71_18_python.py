# assembler.py, before
def _pinned_section(self, state, budget, *, enforce: bool):
    pins = state.pinned.all()
    if not enforce:                         # normal path: enforce=False
        return pins
    pins.sort(key=lambda p: p.last_referenced_step, reverse=True)
    kept, used = [], 0
    for p in pins:
        if used + p.tokens <= budget:
            kept.append(p); used += p.tokens
        else:
            self.trace_drop(p, reason="budget")
    return kept
