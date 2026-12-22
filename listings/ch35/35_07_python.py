def fit_to_budget(g: TaskGraph, budget: PlanBudget) -> FitResult:   # 32.6: max_usd
    est = sum(n.est_cost_usd for n in g.primitives())
    if est <= budget.max_usd:
        return FitResult(plan=g, status="fits", est=est)

    # Try degrading: drop nodes whose goals are marked optional, cheapest
    # value-per-dollar first, until it fits.
    optional = sorted((n for n in g.nodes.values() if n.optional),
                      key=lambda n: n.value_estimate / max(n.est_cost_usd, 1e-6))
    dropped = []
    trimmed = g.copy()
    for n in optional:
        if sum(x.est_cost_usd for x in trimmed.primitives()) <= budget.max_usd:
            break
        trimmed.remove_subtree(n.id)
        dropped.append(n.goal)

    est2 = sum(n.est_cost_usd for n in trimmed.primitives())
    if est2 <= budget.max_usd:
        return FitResult(plan=trimmed, status="degraded", est=est2,
                         dropped=dropped)

    # Nothing left to drop. Refuse, and say what it would take.
    return FitResult(plan=None, status="infeasible", est=est,
                     shortfall=est - budget.max_usd,
                     required=f"${est:.2f} to complete; budget is "
                              f"${budget.max_usd:.2f}",
                     dropped=dropped)
