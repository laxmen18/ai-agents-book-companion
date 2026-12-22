class TokenBucket:
    """Tokens per minute, reserved on estimate and reconciled on completion."""

    def __init__(self, capacity: int, refill_per_s: float, clock=time.monotonic):
        self.capacity, self.refill, self.clock = capacity, refill_per_s, clock
        self.available = float(capacity)
        self.reserved: dict[str, int] = {}
        self.last = clock()

    def _refill(self) -> None:
        now = self.clock()
        self.available = min(self.capacity,
                             self.available + (now - self.last) * self.refill)
        self.last = now

    def reserve(self, call_id: str, estimate: int) -> bool:
        self._refill()
        estimate = min(estimate, self.capacity)    # or a large call would wait forever
        if self.available < estimate:
            return False                       # the caller degrades or waits
        self.available -= estimate
        self.reserved[call_id] = estimate
        return True

    def settle(self, call_id: str, actual: int) -> None:
        estimate = self.reserved.pop(call_id, 0)
        # Give back an over-estimate; charge an under-estimate against the future.
        self.available = min(self.capacity, self.available + (estimate - actual))
