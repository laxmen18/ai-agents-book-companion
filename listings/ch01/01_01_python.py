def handle_duplicate_charge(ticket):
    customer = crm.lookup(ticket.email)
    invoices = billing.invoices(customer.id, month=ticket.month)
    dupes = find_duplicates(invoices)
    if len(dupes) == 2 and dupes[0].amount == dupes[1].amount:
        billing.refund(dupes[1].id)
        email.send(customer, template="refund_issued")
        return Resolution.RESOLVED
    return Resolution.ESCALATE
