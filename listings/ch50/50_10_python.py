def check_claim(claim: str, evidence: list[Evidence], deps) -> Verdict:
    overlap = max(lexical_support(e.text, claim) for e in evidence)
    if overlap > 0.92:                 # verbatim or near; no judge needed
        return Verdict.SUPPORTED
    if overlap < 0.10 and not deps.cfg.paraphrase_heavy:
        return Verdict.UNSUPPORTED     # nothing even topically related
    return deps.judge.verdict(claim, evidence)          # the expensive path
