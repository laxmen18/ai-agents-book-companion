def claim_support(claim: Claim, ev: ResearchEvidence) -> Support:
    spans = ev.supporting_spans(claim)
    origins = cluster_by_origin(spans)            # syndicated copies collapse
    best = max(origins, key=lambda o: o.quality, default=None)
    return Support(
        independent_sources=len(origins),
        best_quality=best.quality if best else 0.0,
        self_interested=all(o.incentive == "self" for o in origins),
        contradicted=ev.contradictions_for(claim))
