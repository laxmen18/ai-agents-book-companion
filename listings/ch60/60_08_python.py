def ensemble_health(votes: list[list[Answer]]) -> EnsembleHealth:
    agreement = mean(fraction_identical(v) for v in votes)
    return EnsembleHealth(
        agreement=agreement,
        effective_voters=len(votes[0]) / (1 + (len(votes[0]) - 1) * agreement),
        warning=("the ensemble has collapsed to about one voter"
                 if agreement > 0.9 else None))
