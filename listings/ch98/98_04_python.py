def spawn_subtasks(ctx: RunContext, specs: list[SubtaskSpec]) -> list[RunSpec]:
    parent, limits = ctx.state, ctx.config.subtasks
    if parent.depth >= 1:
        raise PolicyViolation("sub-tasks may not spawn sub-tasks")    # §60.2
    if len(specs) > limits.max_fanout:
        raise PolicyViolation(f"fan-out {len(specs)} > {limits.max_fanout}")
    share = ctx.budget.remaining() * limits.budget_fraction / len(specs)
    return [RunSpec(run_id=child_id(parent.run_id, parent.step, i),   # derived (§40.5)
                    parent_id=parent.run_id, depth=parent.depth + 1,
                    agent=limits.agent or parent.agent,
                    goal=s.goal, inputs=s.inputs,
                    budget=ctx.budget.child(share),                   # §43.5
                    principal=parent.principal,                       # same identity
                    tools=restrict(ctx.config.tools, s.tools))        # never wider
            for i, s in enumerate(specs)]
