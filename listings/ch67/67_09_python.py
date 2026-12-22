def groundedness(answer: str, evidence: list[Span],
                 splitter: ClaimSplitter, judge: SupportJudge) -> GroundScore:
    claims = splitter.split(answer)              # versioned
    verdicts = [judge.supported(c, evidence) for c in claims]
    unsupported = [c for c, v in zip(claims, verdicts) if v == "no"]
    return GroundScore(
        score=sum(v == "yes" for v in verdicts) / max(len(claims), 1),
        n_claims=len(claims),
        unsupported=unsupported,
        splitter_version=splitter.version,
        judge_version=judge.version)
