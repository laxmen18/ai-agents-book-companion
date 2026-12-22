@dataclass
class CodeTask:
    issue: str                              # the report, as it was filed
    needs_repro: bool = True                # a bug needs a failing test before a fix
    hint_paths: tuple[str, ...] = ()        # files the report names, if any
    expected_files: int = 1                 # how wide the change should be (54.7.1)
    allows_test_removal: bool = False       # only when removing a test IS the task


@dataclass
class CodeRun:
    """The working view of one run at a CodeTask. What must survive a crash
    is in `state` (section 39.2); the rest is rebuilt on resume."""
    state: RunState
    cfg: CodeAgentConfig                    # max_attempts, which checks, limits
    history: list[Message]
    budget: AttemptBudget
    best: VerifyResult | None = None        # the best result so far

    def note_dead_end(self, patch: Patch, result: VerifyResult) -> None: ...
    def request_approval(self, what: object) -> None: ...     # suspends (39.9)
    def suspend(self, reason: str) -> Outcome: ...


def code_task(task: CodeTask, ctx: CodeRun, deps) -> Outcome:
    repro = deps.repro.establish(task)              # section 53.4.3: FIRST
    if repro is None and task.needs_repro:
        return Outcome.needs_human("could not reproduce")

    baseline = deps.verify.run(repro.scope)         # what already fails
    for attempt in range(ctx.cfg.max_attempts):     # section 40.2's guard
        sites = deps.navigate.locate(task, repro)   # Chapter 52
        patch = deps.model.propose_patch(task, sites, ctx.history)
        applied = deps.edit.apply(patch)            # Chapter 53, reversible
        result = deps.verify.run(repro.scope)       # Chapter 53

        if result.passes and result.no_regression(baseline):
            return deps.integrate.hand_off(applied, task, ctx)   # Chapter 54
        if not result.improved_on(ctx.best):        # strict progress
            deps.edit.revert(applied)
            ctx.note_dead_end(patch, result)
        ctx.best = min(ctx.best, result)
    return Outcome.needs_human("attempts exhausted", best=ctx.best)
