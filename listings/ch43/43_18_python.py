def wasted_spend(runs: Iterable[tuple[RunStatus, float]]) -> float:
    """Of everything spent on runs that have ended, the fraction spent on
    runs that ended with nothing: failed, cancelled, reaped. A run that is
    still going, or parked, has wasted nothing yet."""
    ended = [(status, spend) for status, spend in runs if status in FINISHED]
    total = sum(spend for _, spend in ended)
    lost = sum(spend for status, spend in ended if status is not RunStatus.COMPLETED)
    return lost / total if total else 0.0
