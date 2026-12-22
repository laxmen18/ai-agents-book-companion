async def frontier(engine, steps: list[StepShape], concurrencies=(4, 8, 16, 32, 64)):
    rows = []
    for c in concurrencies:
        sem, lat, out_tokens = asyncio.Semaphore(c), [], 0
        t0 = time.monotonic()
        async def one(s):
            nonlocal out_tokens
            async with sem:
                r = await engine.generate(prompt=s.render(), max_tokens=s.out_tokens)
                lat.append((r.ttft, r.decode_s / max(r.out_tokens, 1)))
                out_tokens += r.out_tokens
        await asyncio.gather(*(one(s) for s in steps))
        wall = time.monotonic() - t0
        rows.append({"concurrency": c,
                     "steps_per_s": len(steps) / wall,
                     "ttft_p50": pct([a for a, _ in lat], 50),
                     "ttft_p95": pct([a for a, _ in lat], 95),
                     "per_token_ms_p50": 1000 * pct([b for _, b in lat], 50),
                     "out_tokens_per_s": out_tokens / wall})
    return rows
