def admit(req: RunRequest, health: SystemHealth, deps) -> Admission:
    """Called once, synchronously, before a run exists. Everything it
    decides is recorded on the run, so the trace explains the behaviour."""
    cls = classify(req)                                  # section 42.3.1
    if deps.quota.state_bytes_exceeded(req.tenant):
        return Admission.reject("storage quota exceeded", retry_after=None)

    age = health.oldest_runnable_age(cls)
    target = deps.cfg.latency_target[cls]

    if age < target:
        return Admission.accept(cls)
    if age < 2 * target and cls is Class.INTERACTIVE:
        return Admission.accept(cls, degrade=ladder_for(health))   # 42.4.2
    if cls is Class.BATCH:
        return Admission.accept(cls, not_before=next_quiet_window(deps))
    return Admission.reject("system at capacity",
                            retry_after=estimate_drain(health, cls))
