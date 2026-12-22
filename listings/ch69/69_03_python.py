def cohen_kappa(x: list[bool], y: list[bool]) -> float:
    n = len(x)
    po = sum(a == b for a, b in zip(x, y)) / n
    px, py = sum(x) / n, sum(y) / n
    pe = px * py + (1 - px) * (1 - py)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0

def validate_judge(judge_v: list[bool], human_a: list[bool],
                   human_b: list[bool]) -> dict:
    agreed = [i for i in range(len(human_a)) if human_a[i] == human_b[i]]
    consensus = [human_a[i] for i in agreed]
    j = [judge_v[i] for i in agreed]
    tp = sum(a and b for a, b in zip(j, consensus))
    tn = sum((not a) and (not b) for a, b in zip(j, consensus))
    pos, neg = sum(consensus), len(consensus) - sum(consensus)
    return {"human_kappa": cohen_kappa(human_a, human_b),
            "judge_kappa": cohen_kappa(j, consensus),
            "sensitivity": tp / pos if pos else None,     # judge says pass | truly pass
            "specificity": tn / neg if neg else None,     # judge says fail | truly fail
            "n_consensus": len(consensus)}
