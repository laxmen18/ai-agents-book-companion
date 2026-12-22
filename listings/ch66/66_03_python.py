def evaluate_output(task: EvalTask, run: RunResult, deps) -> OutcomeScore:
    # section 66.5's task: executable checks first, then constraints
    scores = [check(run) for check in task.checks]    # most reliable first
    if task.rubric:                                   # only what they cannot decide
        scores.append(deps.judge.score(task, run.output, task.rubric))
    return combine(scores)
