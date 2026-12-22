def handle_ticket(ticket):
    state = [system_prompt(POLICY), user_message(ticket.body)]
    for step in range(MAX_STEPS):
        decision = model.decide(state, tools=TOOLS)
        if decision.is_final:
            return decision.answer
        result = execute(decision.tool, decision.arguments)
        state.append(decision)
        state.append(result)
    raise StepBudgetExceeded()
