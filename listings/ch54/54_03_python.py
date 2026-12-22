JOURNAL = Tool(
    name="update_journal",
    description=("Record a decision, a confirmed finding, a completed step, "
                 "or something noticed and deliberately not being done. "
                 "Call this whenever you decide something you will need to "
                 "remember, or confirm a fact by observation."),
    schema={"kind": Literal["decision", "finding", "done", "blocked",
                            "out_of_scope"],
            "text": str, "why": str | None, "via": str | None},
    effect=Effect.READ)     # it writes only to run state, not to the world
