def self_review(diff: Diff, journal: WorkJournal, deps) -> list[Concern]:
    concerns = mechanical_checks(diff)                    # the first four rows
    concerns += deps.model.review(
        REVIEW_PROMPT, diff=diff.render(), task=journal.task,
        decisions=journal.decisions)
    # A concern the agent can fix, it fixes. A concern it cannot, it reports.
    return [c for c in concerns if not try_fix(c, deps)]
