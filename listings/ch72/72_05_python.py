def estimate_cost(kind: str, size: float, history: CostHistory) -> CostEstimate:
    # history: past runs of this kind with a size feature (documents, files,
    # accounts to process) and their final cost. Bucketed so the tail is visible.
    runs = history.similar(kind, size, k=200)          # nearest by size
    if len(runs) < 30:
        runs = history.of_kind(kind)                    # fall back to the kind
    costs = sorted(r.cost for r in runs)
    q = lambda f: costs[min(len(costs) - 1, int(f * len(costs)))]
    return CostEstimate(p50=q(0.5), p90=q(0.9), p95=q(0.95),
                        cap=max(5 * q(0.95), history.floor(kind)),
                        n=len(runs))
