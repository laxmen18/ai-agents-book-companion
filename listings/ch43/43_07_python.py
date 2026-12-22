def default_caps(timeouts: dict[str, float], cap: int = 8,
                 slower_than_s: float = 10.0) -> dict[str, int]:
    """A cap on every tool that can hold a slot for a long time, from each
    tool's own timeout. It costs nothing on a good day and bounds the bad
    minute at `cap` slots."""
    return {name: cap for name, timeout_s in timeouts.items() if timeout_s > slower_than_s}
