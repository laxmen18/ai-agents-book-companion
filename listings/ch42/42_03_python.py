class Heartbeat:
    """Renews a lease on a timer while a transition runs, so that a slow
    model call does not cost the worker its run (42.2.1). It says the
    worker is alive. It does not say the run is making progress: that is
    the step counter's job."""

    def __init__(self, store, run_id: str, worker_id: str, lease_s: float):
        self.store, self.run_id, self.worker_id, self.lease_s = store, run_id, worker_id, lease_s
        self.lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def _beat(self) -> None:
        while not self._stop.wait(self.lease_s / 3):
            try:
                self.store.renew(Lease(self.run_id, self.worker_id, 0.0), ttl_s=self.lease_s)
            except LeaseLost:
                self.lost = True
                return

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=self.lease_s)
