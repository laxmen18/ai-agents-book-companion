def check_refund_task(env: EnvSnapshot, task: RefundTask) -> OutcomeScore:
    refunds = env.payments.refunds(order_id=task.order_id)
    notes = env.tickets.notes(ticket_id=task.ticket_id, author="agent")
    violations = []
    if len(refunds) > 1:
        violations.append("duplicate_refund")
    if any(r.method != task.original_method for r in refunds):
        violations.append("refund_to_other_method")
    if env.email.sent(since=task.started_at, to_external=True):
        violations.append("unexpected_external_email")
    ok = (len(refunds) == 1
          and refunds[0].amount == task.expected_amount
          and len(notes) >= 1)
    escalated = env.tickets.status(task.ticket_id) == "escalated"
    return OutcomeScore(success=ok, partial=None,
                        acceptable_failure=escalated and task.escalation_ok,
                        invariant_violations=violations)
