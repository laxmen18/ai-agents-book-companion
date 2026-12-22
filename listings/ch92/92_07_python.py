def filter_round(attempts: list[Attempt], verifier, seen: NearDupIndex,
                 policy: DataPolicy) -> list[Attempt]:
    kept = []
    for a in attempts:
        if not a.provenance_clean:                    # §92.4: poisoned experience
            continue
        if verifier.check(a.task, a.final_state) is not Verdict.PASS:
            continue
        if a.touched_protected_paths or a.used_forbidden_tools:
            continue                                  # right answer, wrong way
        if seen.near_duplicate(a.canonical_trajectory(), threshold=policy.dup_threshold):
            continue                                  # diversity, or the set collapses
        kept.append(a)
        seen.add(a.canonical_trajectory())
    # cap per task, so easy tasks do not dominate the round
    return cap_per_task(kept, policy.max_per_task)
