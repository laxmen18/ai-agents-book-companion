class ConstraintAwarePlanner:
    def __init__(self, model, registry, solver, cfg):
        self.model, self.registry, self.solver, self.cfg = model, registry, solver, cfg

    def plan(self, task: str, budget: Budget) -> PlanResult:
        # 1. Is this a CSP at all? Section 35.1's three tells, asked once.
        shape = classify_shape(self.model, task)     # 'csp' | 'sequential' | 'mixed'
        if shape == "sequential":
            return PlanResult.ok(HierarchicalPlanner(...).plan(task, budget))

        # 2. Formulate, and check the formulation before trusting it.
        csp = formulate(self.model, task)
        if discrepancies := verify_formulation(task, csp):      # section 35.3
            return PlanResult.needs_clarification(discrepancies)

        # 3. Propagate, then solve. Report UNSAT with a core, not a shrug.
        if not ac3(csp.variables, csp.domains, csp.constraints):
            return PlanResult.infeasible(explain_unsat(csp))    # section 35.6
        solution = self.solver.solve(csp, timeout_s=self.cfg.solver_timeout)
        if solution is None:
            return PlanResult.infeasible(explain_unsat(csp))

        # 4. Verify the ANSWER against the ORIGINAL constraints.
        if violated := verify_against_constraints(solution, csp.constraints):
            # The solver does not make this mistake; a post-processing step
            # that "adjusted" the solution does. Fail loudly.
            raise SolverContractViolation(violated)

        # 5. Turn the assignment into an executable plan, then budget it.
        g = self._to_task_graph(task, solution, shape)
        fit = fit_to_budget(g, budget)                          # section 35.5
        if fit.status == "infeasible":
            return PlanResult.infeasible(fit.required)
        return PlanResult.ok(fit.plan, degraded=fit.dropped)
