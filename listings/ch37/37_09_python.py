ASSERTIONS = [
    A("sum_check",   lambda r: abs(sum(i.total for i in r.line_items)
                                   - r.subtotal) <= 1),          # cents
    A("tax_check",   lambda r: abs(r.subtotal + r.tax - r.total) <= 1),
    A("date_order",  lambda r: r.invoice_date <= r.due_date),
    A("currency",    lambda r: r.currency in KNOWN_CURRENCIES),
    A("nonneg",      lambda r: all(i.qty > 0 and i.unit_price >= 0
                                   for i in r.line_items)),
    A("supplier",    lambda r: r.supplier_id in KNOWN_SUPPLIERS),
    A("plausible",   lambda r: 0 < r.total < 10_000_000),
]
