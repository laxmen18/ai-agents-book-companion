def with_retry(fn, *, attempts: int = 3, base: float = 0.25,
               cap: float = 8.0, deadline: float) -> Any:
    last = None
    for i in range(attempts):
        if time.monotonic() >= deadline:
            raise DeadlineExceeded(last)
        try:
            return fn()
        except Transient as exc:
            last = exc
            if i == attempts - 1:
                raise
            # Respect the server first; it knows more than the formula does.
            wait = exc.retry_after or random.uniform(0, min(cap, base * 2 ** i))
            time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
    raise last
