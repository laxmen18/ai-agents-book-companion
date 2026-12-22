def backtrack(assignment: dict, domains: dict, constraints) -> dict | None:
    if len(assignment) == len(domains):
        return assignment
    var = min((v for v in domains if v not in assignment),
              key=lambda v: len(domains[v]))                 # MRV
    for value in sorted(domains[var],
                        key=lambda x: n_eliminated(var, x, domains, constraints)):
        if not consistent_with(assignment, var, value, constraints):
            continue
        saved = {k: set(d) for k, d in domains.items()}      # cheap snapshot
        assignment[var] = value
        domains[var] = {value}
        if ac3(domains.keys(), domains, constraints):        # propagate, then recurse
            if (result := backtrack(assignment, domains, constraints)) is not None:
                return result
        del assignment[var]
        domains.update(saved)                                # undo propagation
    return None
