def _billing_snapshot(email: str) -> str:
    cust = customers_api.find(email=email)
    if not cust:
        # A composite must not report a partial success as a success.
        return tool_error("get_customer_billing_snapshot failed",
                          because=f"no customer with email {email!r}",
                          now_what="check the address, or use "
                                   "search_customers to find them by name")
    orders = orders_api.list(customer_id=cust.id, limit=5)
    invoice = (invoices_api.latest(order_id=orders[0].id)
               if orders else None)
    return render_snapshot(cust, orders, invoice)   # one rendered block
