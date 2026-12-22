class ToolRetriever:
    def __init__(self, registry, always: set[str], k: int = 10):
        self.registry, self.always, self.k = registry, always, k
        self.index = build_index([(t.name, t.example_queries)
                                  for t in registry.all()])

    def for_task(self, task: str) -> list[Tool]:
        hits = self.index.search(task, k=self.k)
        names = self.always | {h.name for h in hits}
        # Sorted, always, for the same reason as section 11.2.3: a set's
        # iteration order is not stable and the prefix cache notices.
        return [self.registry[n] for n in sorted(names)]
