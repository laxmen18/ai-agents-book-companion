def reliance_rates(decisions: list[Decision]) -> dict:
    # Each decision: user_accepted (bool), correct (bool | None if unknown).
    known = [d for d in decisions if d.correct is not None]
    wrong = [d for d in known if not d.correct]
    right = [d for d in known if d.correct]
    over = sum(d.user_accepted for d in wrong)
    under = sum(not d.user_accepted for d in right)
    return {
        "over_trust": over / len(wrong) if wrong else None,
        "over_trust_ci": wilson(over, len(wrong)),
        "under_trust": under / len(right) if right else None,
        "under_trust_ci": wilson(under, len(right)),
        "n_known": len(known), "n_total": len(decisions),
    }
