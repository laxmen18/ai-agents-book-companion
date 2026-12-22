@dataclass
class PlatformGateSuite(GateSuite):         # section 92.7.3's suite, plus week 6
    overhead_budget_ms: float = 150.0       # section 96.4.2

    def overhead_check(self, run: RunSet) -> bool:
        return run.overhead_p95_ms <= self.overhead_budget_ms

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
