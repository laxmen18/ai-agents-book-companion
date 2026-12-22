import time
from functools import wraps

def timed(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            print(f"{func.__name__} took {elapsed_ms:.0f} ms")
    return wrapper

@timed
def look_up_invoice(invoice_id: str) -> dict:
    time.sleep(0.05)  # stands in for a slow database
    return {"id": invoice_id, "amount": 49.0}

print(look_up_invoice("INV-1042"))
