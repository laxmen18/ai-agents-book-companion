def prior_attempts(store, principal: str, task: str, k: int = 3):
    """Answers: have I done this before, and how did it go? Failures are
    worth more than successes here, so they are not ranked by similarity
    alone."""
    hits = store.episodes.search(principal=principal, query=task, limit=k * 4)
    hits.sort(key=lambda e: (e.similarity
                             + (0.15 if e.outcome == "failed" else 0.0)),
              reverse=True)
    return hits[:k]
