def self_consistent_freeform(prompt: str, k: int = 5, threshold: float = 0.85):
    """Voting over prose. Note the extra embedding call and the extra place
    to be wrong: two answers that mean the same thing may not cluster, and
    two that differ in one crucial number may."""
    answers = [ask(prompt, temperature=0.8).message.content
               for _ in range(k)]
    vecs = embed(answers)
    clusters: list[list[int]] = []
    for i in range(k):
        for c in clusters:
            if cosine(vecs[i], vecs[c[0]]) >= threshold:
                c.append(i)
                break
        else:
            clusters.append([i])
    biggest = max(clusters, key=len)
    # Return the MEDOID of the largest cluster, not its first member: the
    # most central answer, not the one that happened to be sampled first.
    medoid = max(biggest,
                 key=lambda i: sum(cosine(vecs[i], vecs[j]) for j in biggest))
    return Vote(answer=answers[medoid], agreement=len(biggest) / k,
                distinct=len(clusters))
