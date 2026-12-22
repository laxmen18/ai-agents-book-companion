def agency_report(agent: AgentId, deps, days: int = 30) -> AgencyReport:
    granted = deps.policy.capabilities(agent)
    used = deps.ledger.capabilities_exercised(agent, since=days_ago(days))
    return AgencyReport(
        granted=len(granted), used=len(used),
        excess=1 - len(used) / max(len(granted), 1),
        never_used=sorted(granted - used))
