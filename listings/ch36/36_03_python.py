def self_consistent(prompt: str, k: int = 5, temperature: float = 0.8):
    answers = [extract_answer(ask(prompt, temperature=temperature))
               for _ in range(k)]
    counts = Counter(canonicalise(a) for a in answers)
    top, n = counts.most_common(1)[0]
    return Vote(answer=top,
                agreement=n / k,             # the confidence signal
                distinct=len(counts))        # high distinct = the model is lost
