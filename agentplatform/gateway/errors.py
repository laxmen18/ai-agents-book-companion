"""errors.py: the gateway's normalized error taxonomy (section 97.2.2).

Providers report the same conditions with different status codes, bodies and
headers. Each adapter maps what it receives to one of seven classes, and
every decision after that (retry, fall back, count against health) is made
on the class alone. The table in section 97.2.2 is `POLICY` below.
"""
from __future__ import annotations

from dataclasses import dataclass

CLASSES = ("rate_limited", "overloaded", "server_error", "timeout",
           "invalid_request", "content_refused", "auth")


@dataclass(frozen=True)
class ClassPolicy:
    retry: bool
    fallback: bool
    counts_against_health: bool


POLICY = {
    "rate_limited":    ClassPolicy(retry=True,  fallback=True,  counts_against_health=False),
    "overloaded":      ClassPolicy(retry=True,  fallback=True,  counts_against_health=True),
    "server_error":    ClassPolicy(retry=True,  fallback=True,  counts_against_health=True),
    "timeout":         ClassPolicy(retry=True,  fallback=True,  counts_against_health=True),
    "invalid_request": ClassPolicy(retry=False, fallback=False, counts_against_health=False),
    "content_refused": ClassPolicy(retry=False, fallback=False, counts_against_health=False),
    "auth":            ClassPolicy(retry=False, fallback=True,  counts_against_health=True),
}

# Raised to the kernel as they are: a different model is not a fix (section 97.2.2).
NON_RETRYABLE = frozenset(c for c, p in POLICY.items() if not p.fallback)

# Attempts on one model before falling back. "Yes, after one retry" is two
# attempts; "once" for a timeout is two; auth is never retried. rate_limited
# retries after the provider's indicated delay while the deadline allows.
MAX_ATTEMPTS = {"rate_limited": 5, "overloaded": 2, "server_error": 2, "timeout": 2,
                "invalid_request": 1, "content_refused": 1, "auth": 1}


class GatewayError(Exception):
    pass


class ProviderError(GatewayError):
    """What an adapter raises. `retry_after` is the provider's indicated delay."""

    def __init__(self, error_class: str, message: str = "", *,
                 retry_after: float | None = None, status: int | None = None):
        if error_class not in POLICY:
            raise ValueError(f"unknown error class {error_class!r}")
        super().__init__(f"{error_class}: {message}" if message else error_class)
        self.error_class = error_class
        self.retry_after = retry_after
        self.status = status


class CapacityTimeout(ProviderError):
    """No capacity within the route's deadline: to the kernel as `rate_limited`
    (section 97.4.2). The kernel decides whether to suspend or answer "under load"."""

    def __init__(self, message: str = "no capacity before the deadline"):
        super().__init__("rate_limited", message)


class Unsupported(ProviderError):
    """The request uses a feature the model does not have (section 97.2.1):
    caught here, not by the provider with an obscure error."""

    def __init__(self, model_id: str, missing: set[str]):
        super().__init__("invalid_request", f"{model_id} does not support {sorted(missing)}")
        self.missing = frozenset(missing)


class RetryableExhausted(GatewayError):
    def __init__(self, error_class: str):
        super().__init__(error_class)
        self.error_class = error_class


class NoModelAvailable(GatewayError):
    """Every model on the route is unevaluated or behind an open breaker. The
    kernel reads the route's `on_exhausted` and pauses or fails the step."""

    def __init__(self, hint: str, on_exhausted: str = "error"):
        super().__init__(f"no model available for route {hint!r}")
        self.hint, self.on_exhausted = hint, on_exhausted


class AllModelsFailed(GatewayError):
    def __init__(self, hint: str, last: Exception | None):
        super().__init__(f"route {hint!r}: every model failed (last: {last})")
        self.hint, self.last = hint, last


class PauseRequested(GatewayError):
    """The primary is unavailable and this step's product prefers to wait
    (section 97.3.1). Not a failure: the kernel suspends the run."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class RouteRejected(GatewayError):
    """A route table the gateway will not load: a fallback with no passing
    evaluation record, or a model the catalogue does not have."""
