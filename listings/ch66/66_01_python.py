def paired_delta(a: dict[str, list[bool]], b: dict[str, list[bool]],
                 n_boot: int = 5000) -> tuple[float, tuple[float, float]]:
    # a[task] and b[task]: success per seed for each configuration.
    tasks = sorted(a.keys() & b.keys())
    per_task = [mean(b[t]) - mean(a[t]) for t in tasks]
    deltas = [mean(random.choices(per_task, k=len(per_task)))
              for _ in range(n_boot)]
    return mean(per_task), (quantile(deltas, 0.025), quantile(deltas, 0.975))
