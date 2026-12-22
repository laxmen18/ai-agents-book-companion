@dataclass(frozen=True)
class Progress:
    """A value that must strictly improve, or the cycle stops."""
    name: str
    expr: str                           # over artifacts, like a criterion's
    direction: Literal["decrease", "increase"]

    def measure(self, artifacts: dict[str, Any]) -> float:
        return float(evaluate(self.expr, artifacts))

    def improved(self, before: float, after: float) -> bool:
        return after < before if self.direction == "decrease" else after > before


REPAIR_PROGRESS = Progress(
    name="failing_tests",
    expr="test_result.failing",
    direction="decrease")
