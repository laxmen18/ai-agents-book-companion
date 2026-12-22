def mine_procedure_candidates(store, task_family: str, floor: float = 0.5):
    """Sequences common to SUCCESSFUL episodes of one task family and
    rare in failed ones. The contrast is what makes a candidate worth
    writing up; a sequence common to both is just what the agent does."""
    succ = store.episodes.by_family(task_family, outcome="succeeded")
    fail = store.episodes.by_family(task_family, outcome="failed")
    s_grams = ngram_share([e.actions for e in succ], n=3)   # section 22.6.3
    f_grams = ngram_share([e.actions for e in fail], n=3)
    return sorted(((seq, share, share - f_grams.get(seq, 0.0))
                   for seq, share in s_grams.items()
                   if share >= floor and share - f_grams.get(seq, 0.0) > 0.25),
                  key=lambda r: -r[2])
