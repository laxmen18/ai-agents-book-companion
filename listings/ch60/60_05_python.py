# 1. A budget on the whole tree, not per node.
ctx.budget.reserve_tree(Resource.USD, plan.estimated_cost())

# 2. Replanning requires progress.
if len(new_plan.open_goals) >= len(old_plan.open_goals):
    return Result.escalate("replanning is not converging", old_plan, results)

# 3. A repeated failure cause is investigated, not replanned around.
if failure_causes(results).most_common(1)[0][1] >= 2:
    return Result.escalate("the same cause failed twice; this needs diagnosis",
                           cause=failure_causes(results).most_common(1)[0][0])
