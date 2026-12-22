KILL_POINTS = [
    "before_intent_checkpoint",
    "after_intent_before_effect",      # the dangerous one
    "after_effect_before_outcome",     # the other dangerous one
    "after_outcome_before_transition",
    "after_transition_before_commit",
    "mid_commit",                      # needs a DB-level fault injector
    "after_commit_before_lease_renew",
]

def test_resumption_at_every_boundary(task, store_factory):
    """For each kill point, for each step: kill the process there, resume,
    and assert the run completes with exactly the effects a clean run had."""
    clean = run_to_completion(task, store_factory())
    for point in KILL_POINTS:
        for step in range(1, clean.steps + 1):
            store = store_factory()
            with kill_at(point, step):
                run_until_killed(task, store)
            resumed = resume_to_completion(task, store)

            assert resumed.answer == clean.answer, (point, step)
            # The real assertion: what the far side saw, exactly as in a clean run.
            assert effect_multiset(resumed) == effect_multiset(clean), (point, step)
            assert no_effect_recorded_twice(store, resumed.run_id), (point, step)
