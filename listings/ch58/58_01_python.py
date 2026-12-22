@dataclass
class TeamTask:
    text: str                           # the user's words, passed on verbatim (58.2)
    requirements: list[Requirement] = field(default_factory=list)   # 60.4 checks these


@dataclass
class TeamPlan:
    subtasks: list[SubtaskSpec]

    def waves(self) -> list[list[SubtaskSpec]]: ...     # by dependency level


@dataclass
class TeamRun:
    """A supervisor's working state for one run of its team."""
    task: TeamTask
    state: RunState                     # its own durable run (39.2)
    journal: WorkJournal                # 54.2: decisions, and what has been tried
    cfg: TeamConfig                     # max_replans, max_depth, fan-out
    budget: BudgetShare                 # the root of the budget tree (58.1.1, 60.9)
    replans: int = 0
    plan_sizes: list[int] = field(default_factory=list)
    spend: Spend = field(default_factory=Spend)
    failures: list[WorkerFailure] = field(default_factory=list)

    def should_stop(self) -> bool: ...


async def supervise(task: TeamTask, ctx: TeamRun, deps) -> Result:
    plan: TeamPlan = deps.model.decompose(task, worker_capabilities=deps.workers.describe())
    results: dict[str, WorkerResult] = {}

    for wave in plan.waves():                      # section 41.2.1's dependency waves
        async with asyncio.TaskGroup() as tg:
            tasks = {s.id: tg.create_task(
                         deps.workers.dispatch(s, budget=s.budget, deadline=s.deadline))
                     for s in wave if s.ready(results)}
        for sid, t in tasks.items():
            results[sid] = t.result()

        if bad := [r for r in results.values() if r.failed]:
            plan = deps.model.replan(plan, results, bad)     # section 32.6
    return deps.model.synthesize(task, results)
