"""Outbound request throttling: a token bucket per client."""
import threading
import time


class RateLimitPolicy:
    """Allow `per_second` requests per second on average, with bursts of
    up to `burst`. acquire() blocks until a token is available."""

    def __init__(self, per_second: float, burst: int | None = None):
        self.rate = per_second
        self.capacity = burst or max(1, int(per_second))
        self.tokens = float(self.capacity)
        self.updated = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity,
                                  self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            time.sleep(wait)
