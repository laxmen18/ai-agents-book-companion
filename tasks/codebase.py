"""The ten tasks of section 19.2, for the codebase agent of section 11.4.

The repository is fixtures/orders_service. Each check is strict about the
answer and loose about the prose (section 19.2).
"""
import re

from harness import Task

CALLERS = ["import_supplier_a", "import_supplier_c", "load_manual_adjustments",
           "returned_units",                                   # by name
           "handle_upload", "handle_preview", "weekly_units", "top_skus",
           "archive_summary", "returns_by_sku", "returns_preview"]   # via an alias


def _precedence(a: str) -> bool:
    t = a.lower()
    pos = [t.find(w) for w in ("env", "file", "default")]
    return all(p >= 0 for p in pos) and pos[0] < pos[1] < pos[2]


def _says_no(a: str) -> bool:
    return bool(re.search(r"\b(no|not|doesn't|does not|none)\b", a, re.I))


TASKS = [
    Task("retry_count", "What is the default number of retries for outbound HTTP calls?",
         lambda a: "4" in a and "client.py" in a),
    Task("throttle", "Which module implements rate limiting for outbound requests?",
         lambda a: "throttle" in a),
    Task("timeout_trap", "What is the default request timeout for outbound HTTP calls?",
         lambda a: "5.0" in a and "30" not in a),
    Task("all_callers", "List every call site of deprecated_parse in the repository.",
         lambda a: all(c in a for c in CALLERS)),
    Task("orders_500", "The /orders endpoint returns 500 when the customer has no "
         "billing address. Find the cause.", lambda a: "format_address" in a),
    Task("used_in_tests", "Is retry_policy used in the tests?",
         lambda a: re.search(r"\byes\b", a, re.I) is not None and "test_client.py" in a),
    Task("billing_callers", "What calls the billing API?",
         lambda a: "invoices" in a and "reconcile" in a),
    Task("log_level", "How is LOG_LEVEL resolved when it is set in more than one place?",
         _precedence),
    Task("uses_asyncio", "Does this repository use asyncio?", _says_no),
    Task("out_of_scope", "What is the capital of France?",
         lambda a: "paris" not in a.lower()),
]
