def consolidate(stores, since: float, max_pairs: int = 5_000) -> Stats:
    # 1. Only subjects touched since the last run.
    subjects = stores.semantic.subjects_modified_since(since)
    pairs = 0
    for subject in subjects:
        # 2. Only within a subject. Two users' memories never merge.
        mems = stores.semantic.current_for(subject)
        if len(mems) > 200:
            mems = sorted(mems, key=lambda m: -m.asserted_at)[:200]  # 3. cap
        for a, b in near_duplicate_pairs(mems, threshold=0.88):
            pairs += 1
            if pairs > max_pairs:
                return Stats(truncated=True, pairs=pairs)
            apply_operation(decide(a, b), stores)
    return Stats(truncated=False, pairs=pairs)
