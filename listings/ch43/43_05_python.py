class ReliableGateway:
    """The model side. A provider that is failing is not retried by this
    layer and not reported as a failed step: the run backs off, holding no
    worker, exactly as it does for a 429, for as long as the breaker or
    the retry budget says. With a fallback configured, that is tried
    first."""

    def __init__(self, inner, rel: Reliability, fallback=None,
                 registry: ToolRegistry | None = None, store=None):
        self.inner, self.rel, self.fallback = inner, rel, fallback
        self.registry, self.store = registry, store
        self.unreadable: dict[str, int] = {}        # run -> unusable answers in a row
        rel.health.has_fallback = fallback is not None

    def complete(self, req, cap):
        req = self._with_notes(req, cap)
        for provider, gateway in ((PRIMARY, self.inner), (FALLBACK, self.fallback)):
            if gateway is None or not self.rel.health.breaker(provider).allow():
                continue
            started = self.rel.clock()
            try:
                completion = gateway.complete(req, cap)
            except RateLimited:
                raise                               # 42.5.2: it never happened
            except MalformedToolCall as exc:        # 44.4: an answer nobody can read
                again = self._unreadable(cap.run_id, exc)
                again.billed = Spend(getattr(exc, "input_tokens", 0),     # and it was paid for
                                     getattr(exc, "output_tokens", 0))
                raise again from exc
            except Exception as exc:
                if getattr(exc, "code", None) == 429:           # an HTTP client's 429
                    raise RateLimited(_retry_after(exc)) from exc
                if not transient(exc):
                    raise                           # a 400 is a bug, not weather
                self.rel.health.note_model(provider, False)
                continue
            self.rel.health.note_model(provider, True, self.rel.clock() - started)
            self.rel.retries.succeeded()
            self.unreadable.pop(cap.run_id, None)
            return completion
        raise RateLimited(self._wait())

    def _wait(self) -> float:
        """How long a run should stay away. A breaker that is not closed
        says so itself, and the runs it sent away come back spread out and
        not together. Otherwise the next attempt is a retry and spends the
        budget; with none left, the run stays away for most of a cooldown."""
        rel = self.rel
        breaker = rel.health.breaker(PRIMARY)
        if breaker.state is not BreakerState.CLOSED:
            return breaker.retry_in() + rel.rng.uniform(0, rel.spread_s)
        if not rel.retries.allow():
            return rel.health.cooldown * rel.rng.uniform(0.5, 1.0)
        return max(rel.backoff(max(1, breaker.failures)), 0.001)
