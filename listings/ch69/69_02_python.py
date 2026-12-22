@dataclass(frozen=True)
class Criterion:
    id: str
    text: str                     # checkable, one property
    critical: bool = False        # failing it fails the run

class RubricJudge:
    kind = "judge"

    def __init__(self, name: str, version: int, criteria: list[Criterion],
                 model: Model, prompt_template: str, both_orders: bool = False):
        self.name, self.version, self.criteria = name, version, criteria
        self.model, self.template = model, prompt_template
        self.is_gate = any(c.critical for c in criteria)

    def score(self, task, snap, trace) -> Score:
        answer = trace.final_answer()
        evidence = trace.retrieved_evidence()           # what the agent saw
        prompt = self.template.format(
            task=task.input, reference=(task.expected or {}).get("answer", "none"),
            evidence=render_evidence(evidence), answer=answer,
            criteria=render_criteria(self.criteria))
        resp = self.model.complete(prompt, temperature=0,
                                   response_schema=FINDINGS_SCHEMA)
        findings = parse_findings(resp)                 # list[Finding]
        by_id = {f.criterion_id: f for f in findings}
        missing = [c.id for c in self.criteria if c.id not in by_id]
        undetermined = [f.criterion_id for f in findings
                        if f.verdict == "cannot_determine"]
        passed = all(by_id.get(c.id) and by_id[c.id].verdict == "pass"
                     for c in self.criteria)
        return Score(self.name, self.version,
                     value=sum(f.verdict == "pass" for f in findings)
                           / max(len(self.criteria), 1),
                     passed=passed and not missing and not undetermined,
                     is_gate=self.is_gate,
                     detail={"findings": [asdict(f) for f in findings],
                             "missing": missing, "needs_human": undetermined,
                             "judge_model": self.model.name,
                             "prompt_sha": sha(self.template)})
