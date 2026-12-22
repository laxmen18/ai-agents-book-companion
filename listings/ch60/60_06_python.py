def explosion_signals(run: TeamRun, baseline: RunStats) -> list[Alert]:   # 58.1's state
    out = []
    if run.replans > baseline.p95_replans:
        out.append(Alert.anomalous_replans(run.replans, baseline.p95_replans))
    if run.plan_sizes and run.plan_sizes[-1] > run.plan_sizes[0]:
        out.append(Alert.plan_growing(run.plan_sizes))
    if run.spend.usd > baseline.p99_spend * 2:
        out.append(Alert.spend_outlier(run.spend.usd))
    causes = Counter(f.cause_class for f in run.failures)
    if causes and causes.most_common(1)[0][1] >= 3:
        out.append(Alert.repeated_cause(*causes.most_common(1)[0]))
    return out
