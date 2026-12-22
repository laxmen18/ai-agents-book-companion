@dataclass(frozen=True)
class Capability:
    principal: str
    permissions: frozenset[str]
    budget: BudgetShare                  # section 58.1.1
    depth: int
    expires_at: float

    def derive(self, *, share: float, permissions: frozenset[str]) -> "Capability":
        assert permissions <= self.permissions        # never widen
        return Capability(
            principal=self.principal,
            permissions=permissions,                  # usually narrower
            budget=self.budget.take(share),           # subtracted from the parent
            depth=self.depth + 1,
            expires_at=min(self.expires_at, now() + MAX_CHILD_LIFETIME))
