def resume_after_approval(run: RunState, decision: ApprovalDecision, deps):
    pending = run.pending_calls                  # the batch the reviewer saw
    if sha256(canonical(pending)) != decision.call_hash:
        raise ApprovalMismatch("the call changed after it was approved")
    if decision.expired(now()):
        return [tool_error(f"{c.name} was not executed", because="the approval expired",
                           now_what="tell the person who started the run")
                for c in pending]                # deny, and the run is told
    cap = decision.mint_capability()
    return [deps.tools.execute(call, capability=cap) for call in pending]
