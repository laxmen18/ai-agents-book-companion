def robustness(task: EvalTask, agent, perturbations: list[Perturbation],
               k: int = 3) -> RobustnessReport:
    base = mean(agent.run(task, seed=s).success for s in range(k))
    rows = []
    for p in perturbations:
        pt = p.apply(task)
        score = mean(agent.run(pt, seed=s).success for s in range(k))
        rows.append((p.name, score - base))
    return RobustnessReport(base=base, deltas=rows,
                            worst=min(d for _, d in rows))
