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

def regression_gate(candidate, baseline, suite: GateSuite, harness) -> GateResult:
    results = {}
    for name, es in suite.parts.items():
        diff = harness.paired_compare(candidate, baseline, es)    # §67.9: paired bootstrap
        results[name] = diff
    target_ok = results["target"].lower_bound > 0                 # it must actually help
    no_regression = all(
        results[n].lower_bound > -suite.tolerance[n]              # a small, declared
        for n in results if n != "target"                         # tolerance per suite
    )
    safety_strict = results["safety"].lower_bound >= 0            # no tolerance here
    return GateResult(passed=target_ok and no_regression and safety_strict,
                      detail=results)
