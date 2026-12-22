"""canary.py: the worker canary for platform releases (section 104.5).

A new kernel version runs on a few workers and takes its share of claims;
its runs are compared, product by product, with the other workers' runs
on each product's guardrails, and with the platform's overhead budget. A
breach rolls back; a stage that has dwelt long enough advances.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import mean

OVERHEAD_BUDGET_MS = 150.0                 # section 96.4.2
STAGES = [0.0, 0.25, 1.0]                  # one worker per claim class (0.0), a quarter, all
DWELL_S = 24 * 3600


@dataclass(frozen=True)
class Guardrail:
    name: str
    higher_is_worse: bool
    relative: float                        # how much worse is a breach, relative
    min_runs: int = 100

    def breached(self, c: list[float], b: list[float]) -> bool:
        """Relative threshold and an interval: worse by more than `relative`,
        and by more than twice the standard error of the difference."""
        if len(c) < self.min_runs or len(b) < self.min_runs:
            return False
        mc, mb = mean(c), mean(b)
        var = lambda xs, m: sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
        se = math.sqrt(var(c, mc) / len(c) + var(b, mb) / len(b))
        worse = (mc - mb) if self.higher_is_worse else (mb - mc)
        return worse > self.relative * abs(mb) and worse > 2 * se


GUARDRAILS = {
    p: [Guardrail("failure_rate", True, 0.25), Guardrail("cost_per_run", True, 0.30),
        Guardrail("step_latency_s", True, 0.30)]
    for p in ("pager", "ask", "maintainer", "gatekeeper")
}


@dataclass
class WorkerFleet:
    current_release: str
    by_release: dict[str, set[str]] = field(default_factory=dict)

    def running(self, release: str) -> set[str]:
        return self.by_release.get(release, set())


@dataclass
class Metrics:
    """Per finished run: product, worker, and each guardrail's value; per
    step, the platform's overhead."""
    runs: list[dict] = field(default_factory=list)
    overheads: dict[str, list[float]] = field(default_factory=dict)   # worker -> ms per step

    def window(self, g: Guardrail, *, product: str, workers: set[str]) -> list[float]:
        return [r[g.name] for r in self.runs if r["product"] == product and r["worker"] in workers]

    def overhead_p95(self, *, workers: set[str]) -> float:
        xs = sorted(x for w in workers for x in self.overheads.get(w, []))
        return xs[int(0.95 * (len(xs) - 1))] if xs else 0.0


@dataclass(frozen=True)
class CanaryDecision:
    action: str                            # rollback | advance | hold
    detail: str = ""
    fraction: float | None = None

    @classmethod
    def rollback(cls, why: str) -> "CanaryDecision":
        return cls("rollback", why)

    @classmethod
    def advance(cls, fraction: float) -> "CanaryDecision":
        return cls("advance", fraction=fraction)

    @classmethod
    def hold(cls) -> "CanaryDecision":
        return cls("hold")


STARTED: dict[tuple[str, int], float] = {}
NOW = [0.0]


def stage_dwell_elapsed(release: str, stage: int) -> bool:
    start = STARTED.setdefault((release, stage), NOW[0])
    return NOW[0] - start >= DWELL_S


def next_fraction(stage: int) -> float:
    return STAGES[min(stage + 1, len(STAGES) - 1)]


def platform_canary_tick(release: str, workers: WorkerFleet, metrics: Metrics,
                         products: list[str], stage: int) -> CanaryDecision:
    canary = workers.running(release)
    control = workers.running(workers.current_release)
    for product in products:
        for g in GUARDRAILS[product]:                     # §102.6, per product
            c = metrics.window(g, product=product, workers=canary)
            b = metrics.window(g, product=product, workers=control)
            if g.breached(c, b):                          # relative threshold + interval
                return CanaryDecision.rollback(f"{product}: {g.name}")
    if metrics.overhead_p95(workers=canary) > OVERHEAD_BUDGET_MS:   # §96.4.2
        return CanaryDecision.rollback("platform overhead over budget")
    if stage_dwell_elapsed(release, stage):
        return CanaryDecision.advance(next_fraction(stage))
    return CanaryDecision.hold()
