class RetryBudget:
    """Retries in the window may not exceed `ratio` of the successes in
    it. The floor lets a quiet system retry at all; past it, a dependency
    that has stopped answering stops being asked."""

    def __init__(self, ratio: float = 0.10, window_s: float = 60.0, floor: int = 10,
                 clock=None):
        self.ratio, self.floor = ratio, floor
        self.successes, self.retries = RollingCount(window_s, clock), RollingCount(window_s, clock)

    def succeeded(self) -> None:
        self.successes.inc()

    def allow(self) -> bool:
        if self.retries.value() >= max(self.floor, self.ratio * self.successes.value()):
            return False                    # a breaker, but for retries
        self.retries.inc()
        return True
