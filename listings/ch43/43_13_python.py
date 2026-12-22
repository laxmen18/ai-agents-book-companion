class DegradationController:
    """Descend at once, as far as the evidence says. Ascend one rung at a
    time, and only after two consecutive healthy intervals."""

    def __init__(self, mode: Mode = Mode.FULL):
        self.mode, self.healthy_intervals = mode, 0

    def evaluate(self, health: HealthView) -> Mode:
        want = self._target_mode(health)
        if want < self.mode:                       # worse: go now
            self.healthy_intervals = 0
            self.mode = want
        elif want > self.mode:                     # better: prove it
            self.healthy_intervals += 1
            if self.healthy_intervals >= 2:
                self.mode = Mode(self.mode + 1)    # ONE rung at a time
                self.healthy_intervals = 0
        else:
            self.healthy_intervals = 0
        return self.mode

    def _target_mode(self, h: HealthView) -> Mode:
        if h.primary_provider_down and h.fallback_provider_down:
            return Mode.REFUSE
        if h.effectful_tool_error_rate > 0.20:  return Mode.READ_ONLY
        if h.primary_provider_down:             return Mode.SINGLE_PROVIDER
        if h.token_refusal_rate > 0.05:         return Mode.NARROW
        if h.p95_latency_ratio > 2.0:           return Mode.NO_SPECULATION
        return Mode.FULL
