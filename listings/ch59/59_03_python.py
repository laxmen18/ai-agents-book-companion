async def process(self, msg: Message) -> Result:
    if time.monotonic() > msg.deadline:
        return Result.refused(f"deadline passed {time.monotonic() - msg.deadline:.1f}s "
                              f"before this was dequeued")
    ...
