"""HTTP client used for every outbound call the service makes."""
import time
import urllib.request

from net.throttle import RateLimitPolicy

DEFAULT_RETRIES = 4
DEFAULT_TIMEOUT = 5.0          # seconds, per attempt
BACKOFF_BASE = 0.25


def retry_policy(attempt: int) -> float:
    """Seconds to wait before retry number `attempt` (1-based)."""
    return BACKOFF_BASE * (2 ** (attempt - 1))


class Client:
    def __init__(self, base_url: str, retries: int = DEFAULT_RETRIES,
                 timeout: float = DEFAULT_TIMEOUT,
                 policy: RateLimitPolicy | None = None):
        self.base_url = base_url.rstrip("/")
        self.retries = retries
        self.timeout = timeout
        self.policy = policy or RateLimitPolicy(per_second=20)

    def get(self, path: str) -> bytes:
        last_exc = None
        for attempt in range(1, self.retries + 1):
            self.policy.acquire()
            try:
                with urllib.request.urlopen(self.base_url + path,
                                            timeout=self.timeout) as resp:
                    return resp.read()
            except OSError as exc:
                last_exc = exc
                time.sleep(retry_policy(attempt))
        raise last_exc
