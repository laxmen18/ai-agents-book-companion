@dataclass
class Stage:
    name: str
    check: Callable[[Any], list[Finding]]
    cost: float
    terminal_on_fail: bool = True      # stop here, or collect and continue?

CASCADE = [
    Stage("schema",      validate_schema,       cost=0.0),
    Stage("assertions",  check_cross_field,     cost=0.0),
    Stage("grounding",   check_against_source,  cost=0.002),
    Stage("rubric",      model_critique,        cost=0.03),
    Stage("human",       queue_for_review,      cost=4.00, terminal_on_fail=False),
]

def cascade(candidate, stages=CASCADE) -> Verdict:
    spent = 0.0
    for stage in stages:
        findings = stage.check(candidate)
        spent += stage.cost
        failures = [f for f in findings if f.verdict == "fail"]
        if failures and stage.terminal_on_fail:
            return Verdict("reject", stage=stage.name, findings=failures,
                           cost=spent)
        if any(f.verdict == "cannot_determine" for f in findings):
            continue                   # push it to the next, more capable stage
    return Verdict("accept", cost=spent)
