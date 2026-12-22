class RunStatus(str, Enum):
    CREATED   = "created"      # exists, not started
    RUNNING   = "running"      # a worker holds it
    SUSPENDED = "suspended"    # waiting; no worker; section 18.4.1
    COMPLETED = "completed"    # terminal, succeeded
    FAILED    = "failed"       # terminal, did not succeed
    CANCELLED = "cancelled"    # terminal, stopped deliberately
    ORPHANED  = "orphaned"     # a worker held it and died      <- new
    REAPED    = "reaped"       # cleaned up after being orphaned <- new
