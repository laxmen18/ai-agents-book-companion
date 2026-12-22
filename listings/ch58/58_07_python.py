def with_repair(stages: list[Stage], check: Stage, max_rounds: int = 2):
    def run(artifact, ctx, deps):
        for round_ in range(max_rounds + 1):
            out = run_all(stages, artifact, ctx, deps)
            verdict = run_stage(check, out, ctx, deps)      # a checking stage
            if verdict.acceptable:
                return out
            if round_ == max_rounds:
                return out.with_note(verdict.problems)      # honest partial
            artifact = artifact.with_feedback(verdict.problems)   # one edge back
        return out
    return run
