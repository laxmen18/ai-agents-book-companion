def plan_retrieval(filter_, index, corpus_size: int) -> Strategy:
    selectivity = index.estimate_selectivity(filter_)      # from statistics
    if selectivity * corpus_size < BRUTE_FORCE_CEILING:    # ~50k vectors
        return Strategy.PREFILTER_EXACT      # faster and exact
    if selectivity < 0.05:
        return Strategy.FILTERED_ANN_HIGH_EF  # raise ef_search to compensate
    return Strategy.FILTERED_ANN
