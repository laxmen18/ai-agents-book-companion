def settle(dispute: Dispute, deps) -> Resolution:
    positions = [a.state_position(dispute) for a in dispute.parties]   # once each
    if agree(positions):
        return Resolution.agreed(positions[0])
    return deps.arbiter.decide(dispute, positions)     # a rule, or a supervisor
