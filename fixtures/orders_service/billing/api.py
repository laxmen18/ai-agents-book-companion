"""Client for the external billing provider."""
from net.client import Client


class BillingClient:
    def __init__(self, base_url: str = "https://billing.example.com/v2"):
        self.http = Client(base_url)

    def invoice_ids_for(self, day: str) -> list[str]:
        return self.http.get(f"/invoices?day={day}").decode().split()

    def create_invoice(self, order_id: str) -> str:
        return self.http.get(f"/invoices/new?order={order_id}").decode()
