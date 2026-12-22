async def shielded(aw):
    """Run `aw` to the end even if this task is cancelled meanwhile. The
    cancellation is DEFERRED, not refused: it is raised here, once `aw` has
    finished and whatever it was writing is written."""
    task = asyncio.ensure_future(aw)
    deferred = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as cancel:
            if task.cancelled():
                raise
            deferred = cancel
    if deferred is not None:
        task.exception()                    # retrieved, so it is not reported as lost
        raise deferred
    return task.result()
