async def delete_principal(principal: str, request_id: str, deps) -> DeletionReport:
    report = DeletionReport(request_id=request_id, principal=principal)
    for run in await deps.runs.non_terminal(principal=principal):
        await deps.kernel.cancel(run.run_id, reason=f"deletion:{request_id}")
        report.add("runs_cancelled", run.run_id)
    await deps.runs.wait_terminal(principal=principal, timeout_s=3600)   # §98.5.1
    report.add("sessions", await deps.sessions.delete(principal=principal))
    report.add("memories", await deps.memory.delete(principal=principal,
                                                   cascade_derived=True))
    report.add("checkpoints", await deps.runs.redact_state(principal=principal))
    segs = await deps.traces.segments_for(principal=principal)
    report.add("segments", await deps.segments.expire_now(segs))       # refcounted
    report.add("eval_tasks", await deps.evals.retire_by_provenance(principal=principal))
    report.add("provider_requests", await deps.providers.request_deletion(
        principal=principal, where_supported=True))                    # §105.5
    report.retained("audit", await deps.audit.count(principal=principal),
                    basis="legal obligation; references and hashes only")
    await deps.audit.record_deletion(report)                           # itself audited
    return report
