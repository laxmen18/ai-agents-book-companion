from dataclasses import dataclass, field

@dataclass(frozen=True)
class ContextBudget:
    window: int
    output_reserve: int
    segments: dict[str, int]          # segment name -> max tokens

    def __post_init__(self) -> None:
        committed = sum(self.segments.values()) + self.output_reserve
        if committed > self.window:
            raise ValueError(
                f"budget oversubscribed: {committed} > {self.window}"
            )

    @property
    def assembly_ceiling(self) -> int:
        return self.window - self.output_reserve
