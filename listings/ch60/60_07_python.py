@dataclass
class Requirement:
    name: str                       # "every claim carries a citation"
    owner: str                      # exactly ONE subtask id
    verified_by: Callable[[Result], bool]

def check_coverage(task: TeamTask, plan: TeamPlan) -> list[str]:
    """Every stated requirement must be owned by exactly one subtask."""
    unowned = [r.name for r in task.requirements
               if not any(s.id == r.owner for s in plan.subtasks)]
    doubled = [r.name for r in task.requirements
               if sum(s.id == r.owner for s in plan.subtasks) > 1]
    return unowned + doubled
