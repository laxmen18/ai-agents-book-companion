def calibration_report(cases, predict, bins: int = 10) -> dict:
    """predict(case) -> (answer, confidence in [0,1]). Reports the reliability
    diagram numerically and the expected calibration error."""
    buckets = [[] for _ in range(bins)]
    for case in cases:
        answer, conf = predict(case)
        b = min(bins - 1, int(conf * bins))
        buckets[b].append(1.0 if case.check(answer) else 0.0)

    rows, ece, n = [], 0.0, sum(len(b) for b in buckets)
    for i, b in enumerate(buckets):
        if not b:
            continue
        stated = (i + 0.5) / bins
        actual = sum(b) / len(b)
        rows.append((round(stated, 2), round(actual, 3), len(b)))
        ece += len(b) / n * abs(stated - actual)      # expected calibration error
    return {"bins": rows, "ece": round(ece, 4)}
