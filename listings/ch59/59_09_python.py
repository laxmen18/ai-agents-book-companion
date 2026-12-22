def brief(sub: SubtaskSpec, parent: TeamRun, policy: HandoffPolicy) -> Briefing:
    return Briefing(
        original_task=parent.task.text,                          # verbatim
        subtask=sub,                                             # typed
        relevant_decisions=[d for d in parent.journal.decisions
                            if d.constrains(sub)],
        inputs={k: parent.state.artifacts[k].ref for k in sub.consumes},  # refs
        failed_approaches=[b for b in parent.journal.blocked
                           if b.concerns(sub.topic)],
        # Everything else is deliberately absent.
        redactions=policy.redact_for(sub.capability),            # section 63.7
    )
