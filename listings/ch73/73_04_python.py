async def stream_and_dispatch(stream, tools: ToolPlane, cap: Capability) -> list[str]:
    parser = IncrementalToolCallParser()
    pending: list[asyncio.Task] = []
    run = partial(asyncio.to_thread, tools.execute)      # section 38.5's plane is sync
    async for chunk in stream:
        for call in parser.feed(chunk):          # yields each call when its JSON closes
            if tools.effect_class(call.name) == Effect.READ:
                pending.append(asyncio.create_task(run(call, cap)))
            else:
                parser.defer(call)                # effectful: wait for the full response
    deferred = [run(c, cap) for c in parser.deferred()]
    return await asyncio.gather(*pending, *deferred)
