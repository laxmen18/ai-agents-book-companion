if len(plan.subtasks) > deps.pool.free_slots() * cfg.overcommit:
    plan = deps.model.coarsen(plan, target=deps.pool.free_slots())
    ctx.note("plan coarsened for available capacity")
