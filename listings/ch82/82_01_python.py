@dataclass
class IncidentBrief:
    incident_id: str
    trigger: AlertSummary                 # what fired, when, threshold vs value
    impact: ImpactEstimate                # error rate, affected endpoints, users
    timeline: list[TimelineEvent]         # alerts, deploys, config changes, flags
    recent_changes: list[Change]          # last 6 h for affected services + deps
    anomalies: list[Anomaly]              # metric shifts vs same hour last week
    log_signatures: list[LogCluster]      # new error clusters, with counts
    trace_hotspots: list[SpanStat]        # where latency moved
    similar_incidents: list[PastIncident] # by alert and signature, with outcomes
    runbooks: list[RunbookMatch]          # matched procedures, with step status
    hypotheses: list[Hypothesis]          # ranked, each with evidence and a test
    unknowns: list[str]                   # what could not be checked, and why
