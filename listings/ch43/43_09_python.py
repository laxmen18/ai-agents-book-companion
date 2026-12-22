@dataclass
class BudgetStack:
    levels: list[Allowance]          # global, tenant, run, step, call

    def remaining(self, kind: Resource) -> float:
        return min(b.remaining(kind) for b in self.levels)

    def remaining_all(self) -> dict[Resource, float]:
        return {k: self.remaining(k) for k in Resource if self.remaining(k) != math.inf}

    def child(self, own: Allowance) -> "BudgetStack":
        clamped = own.clamp_to(self.remaining_all())     # never exceeds parent
        return BudgetStack(self.levels + [clamped])

    def reserve(self, kind: Resource, amount: float) -> bool:
        """At every level, or at none."""
        with _BUDGET_LOCK:
            if amount > self.remaining(kind):
                return False
            for b in self.levels:
                b.held[kind] = b.held.get(kind, 0.0) + amount
            return True

    def settle(self, kind: Resource, reserved: float, actual: float) -> None:
        with _BUDGET_LOCK:
            for b in self.levels:
                b.held[kind] = b.held.get(kind, 0.0) - reserved
                b.spent[kind] = b.spent.get(kind, 0.0) + actual
