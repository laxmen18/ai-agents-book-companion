@dataclass
class RunProfile:
    input_rows: int
    null_rates: dict[str, float]
    deterministic_match_rate: float
    agent_resolved_rate: float
    escalated_rate: float
    output_total: Decimal

def drift_alerts(current: RunProfile, history: list[RunProfile]) -> list[str]:
    alerts = []
    base = median_profile(history[-14:])                      # two weeks of runs
    if not 0.5 <= current.input_rows / base.input_rows <= 2.0:
        alerts.append(f"input volume {current.input_rows} vs typical {base.input_rows}")
    for col, rate in current.null_rates.items():
        if rate - base.null_rates.get(col, 0.0) > 0.10:
            alerts.append(f"{col} is empty in {rate:.0%} of rows (typical "
                          f"{base.null_rates.get(col, 0.0):.0%})")
    if base.deterministic_match_rate - current.deterministic_match_rate > 0.10:
        alerts.append("deterministic match rate fell by more than 10 points; "
                      "the agent is compensating for something")
    return alerts
