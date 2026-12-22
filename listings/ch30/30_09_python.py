def decision_agreement(tasks, agent_factory, compressor_a, compressor_b,
                       n: int = 10) -> dict:
    """Run the same tasks under two compression policies with the model's
    sampling seeded identically, and compare the ACTIONS taken per step."""
    agree, total, diverged_at = 0, 0, Counter()
    for task in tasks:
        for seed in range(n):
            ra = run_seeded(agent_factory(compress=compressor_a), task, seed)
            rb = run_seeded(agent_factory(compress=compressor_b), task, seed)
            for i, (sa, sb) in enumerate(zip(ra.actions, rb.actions)):
                total += 1
                if sa == sb:
                    agree += 1
                else:
                    diverged_at[i] += 1
                    break        # after divergence the runs are incomparable
    return {"agreement": agree / total,
            "first_divergence_histogram": dict(diverged_at)}
