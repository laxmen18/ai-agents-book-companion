import random
import time

class TemporaryError(Exception):
    """A failure worth trying again, like a 503 or a timeout."""

def flaky_lookup(invoice_id: str) -> str:
    if random.random() < 0.7:
        raise TemporaryError("503 Service Unavailable")
    return f"{invoice_id}: $49.00, paid twice"

def with_retries(func, *args, attempts: int = 4, base_delay: float = 0.1):
    for attempt in range(attempts):
        try:
            return func(*args)
        except TemporaryError as error:
            if attempt == attempts - 1:
                raise  # out of attempts: let the caller decide
            delay = base_delay * 2 ** attempt
            print(f"attempt {attempt + 1} failed ({error}); waiting {delay:.1f} s")
            time.sleep(delay)

random.seed(9)
print(with_retries(flaky_lookup, "INV-1042"))
