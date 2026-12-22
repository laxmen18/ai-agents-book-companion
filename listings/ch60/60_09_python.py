@dataclass
class WorkerHealth:
    last_heartbeat: float          # the process is alive
    last_progress: float           # the STEP COUNTER advanced
    steps_completed: int

def classify(h: WorkerHealth, now: float, cfg) -> WorkerStatus:
    if now - h.last_heartbeat > cfg.heartbeat_timeout:
        return WorkerStatus.DEAD               # the process is gone
    if now - h.last_progress > cfg.progress_timeout:
        return WorkerStatus.STUCK              # alive and not progressing
    return WorkerStatus.HEALTHY                # slow is fine
