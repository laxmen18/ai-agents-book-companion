"""evalh.stats: the statistics of section 67.9, applied per task."""
import random
from collections import defaultdict
from statistics import mean
from .legacy import wilson          # section 19.7's function, unchanged

def per_task_rates(outcomes: list[tuple[str, bool]]) -> dict[str, float]:
    by = defaultdict(list)
    for task_id, ok in outcomes:
        by[task_id].append(ok)
    return {t: mean(v) for t, v in by.items()}

def paired_bootstrap(base: dict[str, float], cand: dict[str, float],
                     n_boot: int = 10_000, seed: int = 0
                     ) -> tuple[float, float, float, int]:
    tasks = sorted(base.keys() & cand.keys())
    if not tasks:
        raise ValueError("no common tasks: are these the same suite version?")
    d = [cand[t] - base[t] for t in tasks]
    rng = random.Random(seed)
    boots = sorted(mean(rng.choices(d, k=len(d))) for _ in range(n_boot))
    lo, hi = boots[int(0.025 * n_boot)], boots[int(0.975 * n_boot) - 1]
    return mean(d), lo, hi, len(tasks)

def verdict(delta: float, lo: float, hi: float, higher_is_better=True) -> str:
    if not higher_is_better:              # flip so that positive means better
        delta, lo, hi = -delta, -hi, -lo
    if lo > 0:
        return "improved"
    if hi < 0:
        return "regressed"
    return "no detectable change"

def non_inferior(lo: float, margin: float) -> bool:
    # The lower end of the interval of (candidate - baseline) above -margin.
    return lo > -margin
