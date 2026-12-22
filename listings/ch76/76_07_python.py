def release_for_resume(state: RunState, releases: ReleaseRegistry, runs) -> Manifest:
    started = releases.manifest(runs.config_id(state.run_id))
    status = releases.status(started.release)
    if status == "revoked_for_safety":
        raise SuspendForReview(reason="release revoked", run_id=state.run_id)
    return started            # rolled back for quality or cost: finish as started
