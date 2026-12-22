async def chain(steps, x, gate):                       # prompt chaining
    for prompt, check in steps:
        x = await llm(prompt.format(input=x))
        if check and not check(x):                     # the gate between steps
            raise GateFailed(prompt.name, x)
    return x

async def route(x, classifier, handlers):              # routing
    label = await classifier(x)                        # small model or a classifier
    return await handlers.get(label, handlers["default"])(x)

async def section(x, splitter, worker, merger):        # parallelisation: sectioning
    parts = splitter(x)
    results = await asyncio.gather(*(worker(p) for p in parts))
    return merger(results)

async def vote(x, worker, n, aggregate):               # parallelisation: voting
    samples = await asyncio.gather(*(worker(x, seed=i) for i in range(n)))
    return aggregate(samples)                          # majority, or any-flag for safety checks

async def orchestrate(task, planner, worker, synthesiser, max_workers=6):
    subtasks = (await planner(task))[:max_workers]     # the model decides the split
    results = await asyncio.gather(*(worker(s) for s in subtasks))
    return await synthesiser(task, results)

async def evaluate_optimize(task, generator, evaluator, max_rounds=3):
    draft = await generator(task, feedback=None)
    for _ in range(max_rounds):                        # bounded, always
        verdict = await evaluator(task, draft)
        if verdict.passed:
            return draft
        draft = await generator(task, feedback=verdict.findings)
    return draft                                       # best effort, flagged by caller
