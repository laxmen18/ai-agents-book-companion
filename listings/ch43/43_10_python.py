def check_invariants(s: RunState, max_input_tokens: float | None = None) -> list[Violation]:
    v = []
    if s.step < 0 or s.seq < s.step or s.snapshot_seq > s.seq:
        v.append(Violation.IMPOSSIBLE_COUNTERS)
    if s.status in FINISHED and s.resume is not None:
        v.append(Violation.TERMINAL_WITH_RESUME)
    if s.machine is not S.START and (           # a graph run never starts the machine
            (s.machine is S.ANSWERED) != (s.status is RunStatus.COMPLETED)
            or (s.machine in TERMINAL and s.status not in FINISHED)):
        v.append(Violation.STATUS_DISAGREES)
    spent = s.budget_spent
    if min(spent.input_tokens, spent.output_tokens) < 0 or (
            max_input_tokens is not None and spent.input_tokens > 1.5 * max_input_tokens):
        v.append(Violation.SPEND_IMPLAUSIBLE)
    if any(e.status == "intent" and e.step < s.step for e in s.effects):
        v.append(Violation.STRANDED_INTENT)       # section 39.3.1's window, left open
    if any(e.step > s.step for e in s.effects):
        v.append(Violation.LEDGER_AHEAD)
    if s.plan is not None and structural_checks(s.plan):
        v.append(Violation.PLAN_STRUCTURE)
    if s.plan is not None and _dangling(s):
        v.append(Violation.DANGLING_ARTIFACT)
    return v
