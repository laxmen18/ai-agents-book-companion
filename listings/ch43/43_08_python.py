@dataclass
class Allowance:
    """One level of the hierarchy: what this scope may use, what it has
    used, and what it has promised to work that is in progress. A resource
    with no limit at this level is unlimited at this level."""
    scope: str                                      # global | tenant | run | step | call
    limits: dict[Resource, float]
    spent: dict[Resource, float] = field(default_factory=dict)
    held: dict[Resource, float] = field(default_factory=dict)

    def remaining(self, kind: Resource) -> float:
        if kind not in self.limits:
            return math.inf
        return self.limits[kind] - self.spent.get(kind, 0.0) - self.held.get(kind, 0.0)

    def clamp_to(self, ceiling: dict[Resource, float]) -> "Allowance":
        """This allowance with what it has LEFT brought under `ceiling`. A
        resource it did not limit inherits the ceiling. (Left, not limit:
        a level that has already used some of what the ceiling counts must
        not have that use subtracted twice.)"""
        limits = dict(self.limits)
        for kind, most in ceiling.items():
            used = self.spent.get(kind, 0.0) + self.held.get(kind, 0.0)
            limits[kind] = min(limits.get(kind, math.inf), used + most)
        return replace(self, limits=limits)
