@dataclass
class CancelScope:
    token: CancelToken
    deadline: float | None = None

    def check(self) -> None:
        if self.token.cancelled:
            raise Cancelled(self.token.reason)
        if self.deadline and time.monotonic() > self.deadline:
            raise Cancelled("deadline exceeded")

    def child(self, timeout_s: float | None) -> "CancelScope":
        # A child never outlives its parent, even if it asks for longer.
        own = None if timeout_s is None else time.monotonic() + timeout_s
        both = [d for d in (self.deadline, own) if d is not None]
        return CancelScope(self.token, min(both) if both else None)

    async def run(self, aw):
        """Await `aw`, and stop WAITING when the scope is cancelled or its
        deadline passes. That is all it stops: whatever `aw` set going on
        the far side may still complete (tier two of section 41.4)."""
        task = asyncio.ensure_future(aw)
        stop = asyncio.ensure_future(self.token.wait())
        try:
            done, _ = await asyncio.wait({task, stop}, timeout=self.remaining(),
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            if not task.done():
                task.cancel()               # we stop waiting; that is all
        if task in done:
            return task.result()
        self.check()                        # says why: cancelled, or the deadline
        raise Cancelled("deadline exceeded")

    def remaining(self) -> float | None:
        return None if self.deadline is None else max(0.0, self.deadline - time.monotonic())
