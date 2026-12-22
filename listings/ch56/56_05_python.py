def can_restart(flow: FlowState, ledger: EffectLedger) -> Restart:
    committed = [e for e in ledger.for_flow(flow.flow)
                 if e.status is EffectStatus.DONE and not e.idempotent]
    if committed:
        return Restart.refused(
            f"this flow already performed: {[e.name for e in committed]}. "
            f"Restarting may duplicate them. Escalating instead.")
    return Restart.allowed()
