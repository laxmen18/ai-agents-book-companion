"""Process entry point: logging setup and the route table."""
import logging

import config
from api import orders, invoices, imports

logging.basicConfig(level=config.get("LOG_LEVEL"))

ROUTES = {
    ("GET", "/orders/<id>"): orders.handle_get_order,
    ("GET", "/orders"): orders.handle_list_orders,
    ("POST", "/invoices"): invoices.handle_create_invoice,
    ("POST", "/imports"): imports.handle_upload,
    ("POST", "/imports/preview"): imports.handle_preview,
}
