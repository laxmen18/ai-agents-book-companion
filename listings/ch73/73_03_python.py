def train_router(samples: list[RoutedSample]) -> Router:
    X = [featurise(s.request) for s in samples]
    y = [s.small_ok for s in samples]              # label from replay + check
    model = LogisticRegression(class_weight="balanced").fit(X, y)
    return Router(model, threshold=choose_threshold(model, X, y, max_miss=0.03))

def choose_threshold(model, X, y, max_miss: float) -> float:
    # Pick the lowest threshold at which at most max_miss of the requests routed
    # to the small model would have failed there.
    probs = model.predict_proba(X)[:, 1]
    for th in sorted(set(probs)):
        routed = [yy for p, yy in zip(probs, y) if p >= th]
        if routed and 1 - sum(routed) / len(routed) <= max_miss:
            return th
    return 1.0                                      # never route
