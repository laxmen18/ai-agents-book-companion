@dataclass(frozen=True)
class OutcomeScore:
    success: bool                      # the definition of section 66.6
    partial: float | None              # only for tasks with separable parts
    acceptable_failure: bool           # a correct escalation, section 66.6
    invariant_violations: list[str]    # any of these overrides success

    @property
    def counts_as_success(self) -> bool:
        return (self.success or self.acceptable_failure) \
               and not self.invariant_violations
