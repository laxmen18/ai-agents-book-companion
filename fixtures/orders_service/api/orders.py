"""The /orders endpoints."""
from models.customer import get_customer
from models.order import get_order, orders_for
from util.addr import format_address, format_short
from util.money import format_cents
from api.errors import NotFound, to_response


def order_view(order_id: str) -> dict:
    try:
        order = get_order(order_id)
    except KeyError:
        raise NotFound(f"no order {order_id}")
    customer = get_customer(order.customer_id)
    return {
        "id": order.id,
        "status": order.status,
        "placed_on": order.placed_on.isoformat(),
        "total": format_cents(order.total_cents),
        "ship_to": format_address(customer.shipping_address),
        "bill_to": format_address(customer.billing_address),
        "lines": [{"sku": l.sku, "qty": l.quantity,
                   "total": format_cents(l.total_cents)} for l in order.lines],
    }


def order_list(customer_id: str) -> dict:
    customer = get_customer(customer_id)
    return {
        "customer": customer.name,
        "region": format_short(customer.billing_address),
        "orders": [{"id": o.id, "total": format_cents(o.total_cents)}
                   for o in orders_for(customer_id)],
    }


def handle_get_order(order_id: str) -> tuple[int, dict]:
    """GET /orders/<order_id>"""
    try:
        return 200, order_view(order_id)
    except Exception as exc:
        return to_response(exc)


def handle_list_orders(customer_id: str) -> tuple[int, dict]:
    """GET /orders?customer=<customer_id>"""
    try:
        return 200, order_list(customer_id)
    except Exception as exc:
        return to_response(exc)
