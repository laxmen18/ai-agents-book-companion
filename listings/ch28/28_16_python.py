def propose_profile_change(principal: str, field: str, value, why: str,
                           evidence: list[str]) -> str:
    """The agent may propose. Only the user may accept. The proposal
    is visible in the same surface as the profile itself."""
    if field in LOCKED_FIELDS:            # do_not, languages: user-only
        raise NotProposable(field)
    return store.proposals.put(Proposal(
        principal=principal, field=field, value=value,
        rationale=why, evidence=evidence,      # so the user can check
        proposed_at=time.time(), state="pending"))
