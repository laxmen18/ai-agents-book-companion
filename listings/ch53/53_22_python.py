def fix(task: CodeTask, ctx: CodeRun, deps) -> Outcome:        # section 51.3.1's types
    repro = deps.repro.establish(task)                       # section 51.1
    if repro is None:
        return Outcome.needs_human("could not reproduce", investigation=None)

    base_tests = deps.test.run(deps.select.tests_for(task.hint_paths))
    base_build = deps.build.run()
    inv = Investigation(symptom=repro.describe(), hypotheses=[])

    for attempt in range(ctx.cfg.max_attempts):
        # 1. Investigate until a hypothesis is confirmed (section 53.6).
        while inv.confirmed is None and ctx.budget.ok():
            h = deps.model.next_hypothesis(inv, deps.repo_tools)
            observed = deps.investigate.test(h, repro)        # instrument + run
            inv.record(h, observed)
            if inv.exhausted():
                return Outcome.needs_human("no hypothesis survived", inv)

        # 2. Patch, validate, verify (sections 53.1, 53.2, 53.9).
        with deps.edits.session() as s:
            for block in deps.model.propose_edits(inv.confirmed, deps.repo_tools):
                r = s.apply(block.path, block)
                if not r.ok:
                    deps.model.observe(r.render())            # loud, local, fixable
                    continue

            if v := guard_test_edits(s.applied, task):         # section 53.4.3
                ctx.request_approval(v)

            for check in deps.checks.ascending_cost():         # section 53.9
                result = check.run(changed=s.paths())
                if result.regressed(base_for(check)):
                    inv.record_failure(check, result)
                    s.rollback()
                    break
            else:
                after = deps.test.run(deps.select.tests_for(s.paths()))
                regs = regressions(base_tests, after)          # section 53.4.2
                if not regs.broke and repro.now_passes():
                    return Outcome.fixed(s.commit(), inv, regs)
                s.rollback()

        inv.confirmed = None          # the hypothesis was wrong; keep going
    return Outcome.needs_human("attempts exhausted", inv)
