def worth_speculating(p: float, saves_s: float, cost_usd: float,
                      usd_per_second: float = 0.002) -> bool:
    """Expected latency saved, priced, against expected money wasted."""
    return usd_per_second * p * saves_s > (1 - p) * cost_usd
