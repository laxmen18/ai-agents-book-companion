def verify_against_constraints(solution: dict, constraints: list) -> list[str]:
    """Check the FINAL answer against the ORIGINAL constraints, not against
    whatever formulation the solver was given."""
    return [c.describe() for c in constraints if not c.holds(solution)]
