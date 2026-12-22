def explain_unsat(csp) -> str:
    core = solver.unsat_core(csp)          # minimal conflicting subset
    return ("No schedule satisfies all constraints. The conflict is between:\n"
            + "\n".join(f"  - {c.describe()}" for c in core)
            + "\nRelaxing any one of these would make it solvable.")
