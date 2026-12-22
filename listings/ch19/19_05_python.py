tasks = load_tasks("tasks/codebase.py")

react = evaluate(lambda: Agent(instructions=PROMPT, registry=TOOLS,
                               model=MODEL), tasks, n=20)
plan  = evaluate(lambda: PlannerExecutor(instructions=PROMPT, registry=TOOLS,
                                         model=MODEL), tasks, n=20)

a = report(react, price_in=3.0, price_out=15.0, label="react")
b = report(plan,  price_in=3.0, price_out=15.0, label="planner")
print(compare(a, b))
