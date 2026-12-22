def repair_damage_rate(cases, generate, verify, repair, n: int = 20) -> dict:
    """Of the candidates the verifier REJECTED but that were actually
    correct, how many did repair make worse? This is invisible in an
    accept-rate metric and it is where an over-tight threshold costs you."""
    was_right_rejected = improved = unchanged = damaged = 0
    for case in cases:
        for _ in range(n):
            draft = generate(case)
            truly_ok = case.check(draft)
            findings = verify(draft, case)
            if not any(f.verdict is Verdict.FAIL for f in findings):
                continue                      # accepted; not this metric
            if not truly_ok:
                continue                      # correctly rejected
            was_right_rejected += 1
            fixed = repair(draft, findings)
            if case.check(fixed):
                unchanged += 1                # still correct: no harm done
            else:
                damaged += 1                  # repair broke a correct answer
    return {"false_rejects": was_right_rejected,
            "survived_repair": unchanged,
            "damaged_by_repair": damaged,
            "damage_rate": damaged / max(1, was_right_rejected)}
