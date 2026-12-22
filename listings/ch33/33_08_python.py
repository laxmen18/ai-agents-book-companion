def evaluate_by_execution(state: RepoState) -> float:
    """An exact, policy-independent value. Available only when actions are
    cheap and reversible; worth restructuring a system to obtain."""
    with sandbox(state.repo) as sb:
        sb.apply_patch(state.patch)
        if not sb.compiles():
            return 0.0
        result = sb.run_tests(timeout=120)
        base = state.baseline_passing
        gained = result.passing - base
        broke = max(0, base - result.passing + result.newly_failing)
        # Breaking a passing test is worse than failing to fix a broken one.
        return clamp((gained - 2 * broke) / max(1, state.target_fixes), 0.0, 1.0)
