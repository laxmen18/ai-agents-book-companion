"""POST /invoices: issue an invoice for an order."""
from billing.api import BillingClient
from models.order import get_order


def handle_create_invoice(order_id: str) -> tuple[int, dict]:
    order = get_order(order_id)
    invoice_id = BillingClient().create_invoice(order.id)
    return 201, {"invoice": invoice_id}
