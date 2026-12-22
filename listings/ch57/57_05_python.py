async def summarize_all(doc_ids: list[str], focus: str, deps) -> list[DocSummary]:
    async with asyncio.TaskGroup() as tg:                  # section 41.3
        tasks = [tg.create_task(
                     asyncio.to_thread(sub_context,
                         instruction=f"Summarize for: {focus}",
                         material=[deps.docs.fetch(d)], schema=DocSummary,
                         deps=deps, budget=Budget(usd=0.03, tokens=30_000)))
                 for d in doc_ids[:deps.cfg.max_parallel_subcontexts]]
    return [t.result() for t in tasks]
