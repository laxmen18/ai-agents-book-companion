class Unreliable:
    """A far side that fails at a stated rate and takes a realistic time,
    both from a seed, so that a failure in a test can be had again."""

    def __init__(self, seed: int, error_rate: float = 0.019,    # of the order of 43.1's
                 median_s: float = 0.08, slow_one_in: int = 16, sleep=time.sleep):
        self.rng, self.error_rate = random.Random(seed), error_rate
        self.median_s, self.slow_one_in, self.sleep = median_s, slow_one_in, sleep
        self.calls = self.failures = 0

    def latency(self) -> float:
        """Most calls near the median; one in `slow_one_in` ten times
        slower. The tail is where timeouts and concurrency get tested."""
        slow = self.rng.random() < 1 / self.slow_one_in
        return self.rng.lognormvariate(math.log(self.median_s * (10 if slow else 1)), 0.4)

    def before(self, name: str) -> None:
        self.calls += 1
        self.sleep(self.latency())
        if self.rng.random() < self.error_rate:
            self.failures += 1
            raise Transient(f"{name}: injected failure")
