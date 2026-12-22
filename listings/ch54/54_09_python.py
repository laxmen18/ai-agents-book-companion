def await_ci(pr: PullRequest, ctx: CodeRun, deps) -> CiOutcome:
    deps.timers.set(ctx.state.run_id, fire_at=now() + timedelta(minutes=2),
                    kind="poll_ci", payload={"pr": pr.number})
    return ctx.suspend(reason="waiting for CI")      # zero cost while waiting
