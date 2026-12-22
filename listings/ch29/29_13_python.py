def memory_counterfactual(tasks: list[MemoryTask], agent_factory,
                          stores, n: int = 10) -> str:
    on, off = [], []
    for task in tasks:
        for _ in range(n):
            # A fresh, isolated store per repetition: memory written by one
            # repetition must not leak into the next, or the measurement
            # is of the run order rather than of memory.
            scratch = stores.fork_empty()
            for prior in task.setup:
                agent_factory(memory=scratch).run(prior)     # writes memories
            on.append(run_once(lambda: agent_factory(memory=scratch), task))
            off.append(run_once(lambda: agent_factory(memory=NullMemory()), task))

    a = report(off, PRICE_IN, PRICE_OUT, label="memory off")
    b = report(on, PRICE_IN, PRICE_OUT, label="memory on")
    return compare(a, b) + "\n" + per_requirement(on, tasks)
