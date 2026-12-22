@dataclass
class TestBaseline:
    passed: set[str]
    failed: set[str]
    errored: set[str]
    skipped: set[str]
    duration_s: float

    def all(self) -> set[str]:
        return self.passed | self.failed | self.errored | self.skipped

def regressions(before: TestBaseline, after: TestBaseline) -> Regressions:
    return Regressions(
        broke=(before.passed & (after.failed | after.errored)),   # ours
        fixed=(before.failed & after.passed),                     # good
        still_failing=(before.failed & after.failed),             # NOT ours
        new_tests=(after.passed | after.failed) - before.all())
