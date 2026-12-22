async def latency_benchmark(configs: dict[str, AgentConfig], tasks, runs_per=5,
                            concurrency=8, warmup=1) -> dict[str, LatencyReport]:
    jobs = [(name, t, i) for name in configs for t in tasks
            for i in range(warmup + runs_per)]
    random.Random(0).shuffle(jobs)                      # interleave configurations
    sem = asyncio.Semaphore(concurrency)
    results = defaultdict(list)

    async def one(name, task, i):
        async with sem:
            r = await run_agent(configs[name], task)
            if i >= warmup:                              # discard warm-up runs
                results[name].append(r.trace.wall_time_to_first_answer_token())

    await asyncio.gather(*(one(*j) for j in jobs))
    return {n: LatencyReport(p50=pct(v, 50), p95=pct(v, 95),
                             p95_ci=bootstrap_pct(v, 95), n=len(v))
            for n, v in results.items()}
