def should_verify(p_correct: float, *, u_right: float, u_wrong: float,
                  u_escalate: float, verify_cost: float,
                  verifier_accuracy: float = 1.0) -> tuple[bool, float]:
    """Returns (verify?, VOI). Handles an imperfect verifier, which is the
    only kind you have."""
    # Best action with no further information.
    v_answer = p_correct * u_right + (1 - p_correct) * u_wrong
    v_without = max(v_answer, u_escalate)

    # With a verifier of accuracy q: P(says yes) and the posteriors.
    q = verifier_accuracy
    p_yes = p_correct * q + (1 - p_correct) * (1 - q)
    post_yes = (p_correct * q) / p_yes if p_yes else 0.0
    post_no = (p_correct * (1 - q)) / (1 - p_yes) if p_yes < 1 else 0.0

    branch_yes = max(post_yes * u_right + (1 - post_yes) * u_wrong, u_escalate)
    branch_no = max(post_no * u_right + (1 - post_no) * u_wrong, u_escalate)
    v_with = p_yes * branch_yes + (1 - p_yes) * branch_no

    voi = v_with - v_without
    return voi > verify_cost, voi
