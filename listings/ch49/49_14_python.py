def classify_contradiction(a: Evidence, b: Evidence, claim: Claim,
                           deps) -> Contradiction:
    if a.source.updated and b.source.updated:
        delta = abs((a.source.updated - b.source.updated).days)
        if delta > deps.cfg.staleness_days:
            return Contradiction.stale(newer=max(a, b, key=lambda e:
                                                 e.source.updated))
    scopes = deps.model.extract_scopes(a.text, b.text, claim.text)
    if scopes.disjoint:
        return Contradiction.scope(scopes)
    if a.source.tier != b.source.tier:
        return Contradiction.authority(primary=min(a, b,
                                                   key=lambda e: e.source.tier))
    return Contradiction.genuine(a, b)          # the honest case
