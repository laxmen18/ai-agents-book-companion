"""Reconcile shipped orders against billing."""
from billing.api import BillingClient
from util.parse import deprecated_parse


def load_manual_adjustments(lines):
    return [deprecated_parse(l) for l in lines if l.strip()]


def reconcile_day(day: str) -> list[str]:
    billing = BillingClient()
    invoiced = set(billing.invoice_ids_for(day))
    return sorted(invoiced)
