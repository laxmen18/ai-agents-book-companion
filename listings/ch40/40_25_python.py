class WorkerPool:
    """Bounded, non-blocking harvest. `drain` never waits, because the
    caller is a tick (section 40.7) and not a loop."""

    def __init__(self, size: int):
        self.size = size
        self._exec = ThreadPoolExecutor(max_workers=size)
        self._live: dict[str, Future] = {}

    def free_slots(self) -> int:
        return self.size - len(self._live)

    def submit(self, node, fn) -> None:
        self._live[node.id] = self._exec.submit(fn)

    def drain(self) -> list[tuple[str, Outcome]]:
        done = [(nid, f) for nid, f in self._live.items() if f.done()]
        for nid, _ in done:
            del self._live[nid]
        return [(nid, _outcome_of(nid, f)) for nid, f in done]

    def wait(self, timeout: float | None = None) -> None:
        """For a caller that IS a loop: block until something has finished.
        It harvests nothing; drain() does that."""
        if self._live:
            wait_for(list(self._live.values()), timeout, return_when=FIRST_COMPLETED)

    def cancel(self, node_ids: set[str]) -> None:
        for nid in node_ids & self._live.keys():
            self._live[nid].cancel()        # section 41.4: this is a REQUEST
