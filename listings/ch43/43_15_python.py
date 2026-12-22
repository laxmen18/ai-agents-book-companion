def worth_asking(p_alone: float, value_usd: float, more_usd: float,
                 human_usd: float = 2.50, p_human: float = 0.95) -> bool:
    """Escalation as a priced action (43.8, by 34.4's arithmetic): ask when
    the expected value of asking, net of what an interruption costs, beats
    the expected value of carrying on, net of what carrying on costs."""
    return p_human * value_usd - human_usd > p_alone * value_usd - more_usd
