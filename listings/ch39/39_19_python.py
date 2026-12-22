@contextmanager
def kill_at(point: str, step: int):
    """Raise a synthetic fatal error at a named boundary. The kernel must
    treat it exactly as it would a SIGKILL: no cleanup, no finally block
    that writes anything."""
    token = _KILL.set((point, step))
    try:
        yield
    except SimulatedCrash:
        pass                      # expected; the run is now mid-flight
    finally:
        _KILL.reset(token)


def checkpoint_hook(point: str, step: int) -> None:
    """Called at every boundary in KILL_POINTS. A no-op in production."""
    armed = _KILL.get()
    if armed == (point, step):
        raise SimulatedCrash(point, step)
