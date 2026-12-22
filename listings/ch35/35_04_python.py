SOLVE_CSP = Tool(
    name="solve_constraints",
    description=(
        "Solve a constraint satisfaction problem. Give variables with their "
        "domains and a list of constraints. Returns a satisfying assignment, "
        "or, if none exists, the smallest set of constraints that conflict.\n"
        "Use this for scheduling, assignment, and configuration. Do NOT try "
        "to satisfy interacting constraints yourself.\n"
        'Example: solve_constraints(variables={"m1": {"type": "slot", '
        '"domain": "mon-fri 09:00-17:00 /30min"}}, constraints=[...])'
    ),
    schema={
        "type": "object",
        "properties": {
            "variables": {"type": "object"},
            "constraints": {"type": "array", "items": CONSTRAINT_SCHEMA},
            "objective": {"type": "string",
                          "enum": ["satisfy", "minimise", "maximise"],
                          "default": "satisfy"},
            "objective_expr": {"type": "string"},
        },
        "required": ["variables", "constraints"],
        "additionalProperties": False,
    },
    handler=_solve,
    effect=Effect(klass=Effect.READ, idempotent_with_key=True,
                  requires_approval=False, trust=Trust.TRUSTED),
)
