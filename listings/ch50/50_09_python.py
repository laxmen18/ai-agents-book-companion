def groundedness(answer: str, evidence: list[Evidence], deps) -> Groundedness:
    claims = deps.model.atomize(answer)      # one assertion per claim
    results = []
    for c in claims:
        best = max((deps.nli.entails(e.text, c) for e in evidence), default=0.0)
        results.append(ClaimResult(
            claim=c,
            score=best,
            verdict=(Verdict.SUPPORTED if best >= deps.cfg.support_floor
                     else Verdict.UNSUPPORTED if best > deps.cfg.contra_ceiling
                     else Verdict.CONTRADICTED)))
    return Groundedness(results,
                        rate=mean(r.verdict is Verdict.SUPPORTED for r in results))
