@dataclass
class Belief:
    """What the agent thinks is true, with how it came to think so. This is
    the context window, structured."""
    claims: dict[str, Claim]          # keyed by a proposition id

@dataclass
class Claim:
    text: str
    p: float                          # subjective probability
    evidence: list[str]               # span ids that support it
    observed_at: float
    source: str                       # tool name, or 'inferred'

    def staleness_discount(self, now: float, half_life_s: float) -> float:
        """An old observation is weaker evidence about the present. Section
        34.3.3's first prediction, priced."""
        age = now - self.observed_at
        return 0.5 + 0.5 * math.exp(-age / half_life_s) if self.source != "inferred" \
               else 0.5

    def effective_p(self, now: float, half_life_s: float) -> float:
        d = self.staleness_discount(now, half_life_s)
        return 0.5 + (self.p - 0.5) * d      # decays toward maximum uncertainty
