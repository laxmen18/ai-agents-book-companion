# orders_service (fixture)

A small order-management service used by the Chapter 1 and Chapter 11 examples.
It contains one planted defect: `GET /orders/<id>` returns 500 for a customer
with no billing address, because `util/addr.py:format_address` dereferences
`billing_address.line1` without a null check. The agent's task is to find it.
Do not fix it here; the tests depend on it.
