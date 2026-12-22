class WorkerPool:
    """Bounded, non-blocking harvest. `drain` never waits, because the
    caller is a tick (section 40.7) and not a loop."""
    def __init__(self, size: int):
        self._exec = ThreadPoolExecutor(max_workers=size)
        self._live: dict[str, Future] = {}

    def submit(self, node, fn) -> None:
        self._live[node.id] = self._exec.submit(fn)

    def drain(self) -> list[tuple[str, Outcome]]:
        done = [(nid, f) for nid, f in self._live.items() if f.done()]
        for nid, _ in done:
            del self._live[nid]
        return [(nid, _outcome_of(f)) for nid, f in done]

    def cancel(self, node_ids: set[str]) -> None:
        for nid in node_ids & self._live.keys():
            self._live[nid].cancel()        # section 41.4: this is a REQUEST
