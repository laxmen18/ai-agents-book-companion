class Verdict(Enum):
    PASS = "pass"                  # the check ran and was satisfied
    FAIL = "fail"                  # the check ran and was violated
    ABSTAIN = "cannot_determine"   # the check does not apply, or could not run
