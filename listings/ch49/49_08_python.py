def compact(self, budget_tokens: int, deps) -> None:
    """Three tiers, applied in order until the state fits."""
    # 1. Settled claims keep a one-line summary of their support.
    for c in self.claims.values():
        if c.status is ClaimStatus.SUPPORTED and c.confidence > 0.8:
            for ev_id in c.supported_by:
                self.evidence[ev_id].compact_to(deps.summarize_one_line)

    # 2. Evidence supporting nothing is dropped entirely, keeping a stub
    #    so the loop does not re-retrieve it (section 49.3.1's dedup).
    for ev in list(self.evidence.values()):
        if not ev.supports and not ev.contradicts and self.fits() is False:
            self.evidence[ev.ev_id] = ev.to_stub()      # id + doc_id + hash

    # 3. Contested evidence is NEVER compacted.
    #    Section 49.7 needs the exact wording to classify the conflict.
