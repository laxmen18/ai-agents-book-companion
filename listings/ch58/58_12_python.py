async def supervise(task: TeamTask, ctx: TeamRun, deps) -> Result:
    plan: TeamPlan = deps.model.decompose(task, worker_capabilities=deps.workers.describe())
    results: dict[str, WorkerResult] = {}

    for wave in plan.waves():
        budget = ctx.budget.split_among(wave)              # 1. bounded per worker
        async with asyncio.TaskGroup() as tg:
            tasks = {s.id: tg.create_task(deps.workers.dispatch(
                         s, original_task=task.text,        # 2. verbatim, section 58.2
                         budget=budget[s.id], deadline=s.deadline))
                     for s in wave if s.ready(results)}
        for sid, t in tasks.items():
            r = t.result()
            if not r.schema_valid:                          # 3. typed boundary
                r = await deps.workers.retry_with_feedback(sid, r.schema_errors)
            results[sid] = r

        if bad := [r for r in results.values() if r.failed]:
            if ctx.replans >= ctx.cfg.max_replans:
                return Result.partial(results, reason="replan budget exhausted")
            plan = deps.model.replan(plan, results, bad)
            ctx.replans += 1
    return deps.model.synthesize(task, results)
