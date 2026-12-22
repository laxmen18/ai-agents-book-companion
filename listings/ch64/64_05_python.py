@contextmanager
def run_identity(run: RunContext, policy: Policy):
    ident = cloud.create_workload_identity(name=f"agent-run-{run.state.run_id}")
    role = policy.role_for(run.capability)          # narrowest that fits
    cloud.bind(ident, role, expires_in=run.capability.expires_at - time.time())
    try:
        yield ident
    finally:
        cloud.revoke(ident)                         # always, even on crash
