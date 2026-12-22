@dataclass
class SubtaskSpec:
    ...
    criticality: Literal["required", "improves", "optional"]

def assess(plan: TeamPlan, results: dict[str, WorkerResult]) -> Assessment:
    failed = {s for s in plan.subtasks if results[s.id].failed}
    if any(s.criticality == "required" for s in failed):
        return Assessment.cannot_complete([s.id for s in failed
                                           if s.criticality == "required"])
    return Assessment.degraded(
        missing=[s.goal for s in failed],
        coverage=1 - len(failed) / len(plan.subtasks))
