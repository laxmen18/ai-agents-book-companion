merged = merge(results, policy)
if merged.conflicts and not report.includes_conflicts:
    raise AggregationLostInformation(len(merged.conflicts))
