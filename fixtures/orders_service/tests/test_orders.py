from datetime import date
from models.customer import Address, Customer, add_customer
from models.order import Order, OrderLine, add_order
from api.orders import handle_get_order

HOME = Address("1 Rue X", None, "Lyon", "69001", "FR")


def test_order_with_billing_address():
    add_customer(Customer("c1", "A", "a@x", HOME, billing_address=HOME))
    add_order(Order("o1", "c1", date(2026, 3, 1), [OrderLine("s", 2, 500)]))
    status, body = handle_get_order("o1")
    assert status == 200 and body["total"] == "10.00 EUR"
