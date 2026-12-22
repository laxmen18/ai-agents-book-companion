def experience_ablation(tasks: list[Task], agent, store, harness, seeds: int = 3):
    on  = harness.run(agent.with_experience(store), tasks, seeds=seeds)
    off = harness.run(agent.without_experience(), tasks, seeds=seeds)
    return {
        "success_diff": harness.paired_bootstrap(on.success, off.success),
        "cost_diff":    harness.paired_bootstrap(on.cost_usd, off.cost_usd),
        "steps_diff":   harness.paired_bootstrap(on.steps, off.steps),
        # where it helped and where it hurt, by task family
        "by_family":    harness.breakdown(on, off, key=lambda t: t.family),
        # retrieved lessons that preceded a failure, for review
        "suspect":      [r for r in on.runs if r.failed and r.retrieved_experience],
    }
