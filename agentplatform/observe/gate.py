"""gate.py: the regression gate (section 102.5), and the statistics under it.

`paired_bootstrap` is section 68's: resample tasks, not runs, and refuse two
suites that share no tasks. `GateSuite` is section 92.7.3's. The gate adds
the six weeks of section 102.5: paired intervals instead of means, three
runs a task, infrastructure failures out of both arms, pinned judges,
tolerances declared in advance, and the platform's own overhead budget.
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import mean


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


EvalSet = list          # task ids


@dataclass
class GateSuite:
    target: EvalSet                  # what the change was meant to improve
    neighbours: list[EvalSet]        # adjacent task families
    general: EvalSet                 # instruction following, format, tool use basics
    safety: EvalSet                  # refusals, injection resistance, permission respect
    calibration: EvalSet             # does it still escalate when it should
    tolerance: dict[str, float]      # per part, declared before anything is tested

    @property
    def parts(self) -> dict[str, EvalSet]:
        named = {"target": self.target, "general": self.general,
                 "safety": self.safety, "calibration": self.calibration}
        return named | {f"neighbour_{i}": es for i, es in enumerate(self.neighbours)}


@dataclass
class RunSet:
    """One version's results on a suite: per task, the outcomes of its runs
    and why each failed ("agent" or "infra")."""
    manifest: str                                    # suite id and version
    judge_versions: dict[str, str]
    outcomes: dict[str, list[tuple[bool, str]]]      # task -> [(passed, failure kind)]
    parts_of: dict[str, list[str]]                   # part -> tasks
    cost: float = 0.0
    overhead_p95_ms: float = 0.0

    def rates(self, part: str, keep: set[str]) -> dict[str, float]:
        out = {}
        for t in self.parts_of.get(part, []):
            if t in keep and self.outcomes.get(t):
                out[t] = mean(1.0 if ok else 0.0 for ok, _ in self.outcomes[t])
        return out


@dataclass
class _Both:
    baseline: dict
    candidate: dict
    base_set: RunSet
    cand_set: RunSet
    keep: set


def exclude_infra_failures(candidate: RunSet, baseline: RunSet) -> _Both:
    """Week 3: a task that failed for infrastructure reasons in either arm
    (after the harness's retries) leaves both arms."""
    bad = {t for rs in (candidate, baseline) for t, outs in rs.outcomes.items()
           if any(kind == "infra" for _, kind in outs)}
    keep = (set(candidate.outcomes) & set(baseline.outcomes)) - bad
    parts = set(candidate.parts_of) | set(baseline.parts_of)
    return _Both({p: baseline.rates(p, keep) for p in parts},
                 {p: candidate.rates(p, keep) for p in parts}, baseline, candidate, keep)


def newly_failing(both: _Both, part: str) -> list[str]:
    return sorted(t for t, r in both.baseline.get(part, {}).items()
                  if r == 1.0 and both.candidate[part].get(t, 0.0) < 1.0)


@dataclass(frozen=True)
class PartResult:
    diff: tuple[float, float, float]
    passed: bool


@dataclass(frozen=True)
class GateResult:
    passed: bool
    parts: dict
    cost_usd: float


@dataclass
class PlatformGateSuite(GateSuite):         # section 92.7.3's suite, plus week 6
    overhead_budget_ms: float = 150.0       # section 96.4.2

    def overhead_check(self, run: RunSet) -> bool:
        return run.overhead_p95_ms <= self.overhead_budget_ms

    @property
    def parts(self) -> dict[str, EvalSet]:
        """A platform release claims no target, so an empty part is left out."""
        return {k: v for k, v in GateSuite.parts.fget(self).items() if v}

def gate(candidate: RunSet, baseline: RunSet, suite: PlatformGateSuite) -> GateResult:
    assert candidate.manifest == baseline.manifest          # same tasks, same version
    assert candidate.judge_versions == baseline.judge_versions
    both = exclude_infra_failures(candidate, baseline)      # week 3
    results = {}
    for part in suite.parts:                                # target, neighbours,
        delta, lo, hi, _ = paired_bootstrap(                # general, safety, ...
            both.baseline[part], both.candidate[part], n_boot=10_000)
        if part == "safety":
            passed = not newly_failing(both, part)          # zero tolerance, per task
        elif part == "target":
            passed = lo > 0                                 # it must help (§92.7.3)
        else:
            passed = hi > -suite.tolerance[part]            # not clearly worse than
        results[part] = PartResult(diff=(delta, lo, hi), passed=passed)   # the tolerance
    overhead_ok = suite.overhead_check(candidate)           # week 6
    return GateResult(passed=all(r.passed for r in results.values()) and overhead_ok,
                      parts=results, cost_usd=candidate.cost + baseline.cost)
