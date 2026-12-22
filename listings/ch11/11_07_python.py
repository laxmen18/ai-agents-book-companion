@dataclass
class Budget:
    max_steps: int = 20
    max_input_tokens: int = 400_000
    max_seconds: float = 300.0

    def exceeded(self, *, steps: int, input_tokens: int,
                 elapsed: float) -> str | None:
        if steps >= self.max_steps:
            return f"step budget: {steps}"
        if input_tokens >= self.max_input_tokens:
            return f"token budget: {input_tokens}"
        if elapsed >= self.max_seconds:
            return f"time budget: {elapsed:.0f}s"
        return None
