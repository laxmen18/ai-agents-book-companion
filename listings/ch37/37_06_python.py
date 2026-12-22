def verify_repair_loop(draft, source, rubric, verifier, repairer,
                       max_rounds: int = 3):
    seen = {normalise(draft)}
    for round_i in range(max_rounds):
        findings = verifier(draft, source, rubric)
        failures = [f for f in findings if f.verdict == "fail"]
        unknown = [f for f in findings if f.verdict == "cannot_determine"]
        if not failures and not unknown:
            return Outcome(draft, status="verified", rounds=round_i)
        if unknown and not failures:
            return Outcome(draft, status="needs_human", findings=unknown)

        # TARGETED: repair only what was named, leave the rest alone.
        draft = repairer(draft, failures)

        h = normalise(draft)
        if h in seen:
            return Outcome(draft, status="oscillating", rounds=round_i + 1)
        seen.add(h)
    return Outcome(draft, status="unresolved", findings=failures)
