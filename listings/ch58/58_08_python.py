def debate(question: str, rounds: int, deps) -> Verdict:
    positions = [deps.advocate(question, side=s) for s in ("for", "against")]
    transcript = []
    for r in range(rounds):
        for i, adv in enumerate(positions):
            rebuttal = adv.respond(question, transcript, own_side=i)
            transcript.append(rebuttal)
            if rebuttal.concedes:                     # a real outcome, allow it
                return Verdict.conceded(other=1 - i, transcript=transcript)
    return deps.judge.decide(question, transcript)    # the weak link
