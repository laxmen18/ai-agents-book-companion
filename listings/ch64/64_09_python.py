class Sandbox:
    """Lifecycle owned by the runtime, never by the agent."""

    def __init__(self, run: RunState, image: str, workspace_ref: str,
                 wall_clock_s: float, deps):
        self.run, self.deps = run, deps
        self.id = deps.provisioner.create(run.run_id, image, workspace_ref)
        self.deadline = time.monotonic() + wall_clock_s    # the task's, from its budget

    def exec(self, argv: list[str], timeout_s: int) -> ExecResult:
        timeout_s = min(timeout_s, self.deadline - time.monotonic())
        if timeout_s <= 0:
            raise DeadlineExceeded(self.run.run_id)
        # argv, never a shell string: section 53.5.2
        return self.deps.runtime.exec(self.id, argv, timeout_s=timeout_s,
                                      env=self.deps.env_for(self.run))

    def close(self) -> None:
        self.deps.runtime.destroy(self.id)          # the VM, not just the process
        self.deps.provisioner.delete_volume(self.id)
        self.deps.audit.record(SandboxClosed(self.run.run_id))
