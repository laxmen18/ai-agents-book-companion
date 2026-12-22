import time

TTL_SECONDS = 60
cache = {}                              # key -> (when we stored it, the value)

def slow_lookup(customer_id):
    time.sleep(0.5)                     # pretend the billing system takes half a second
    return {"customer_id": customer_id, "plan": "annual"}

def cached_lookup(customer_id):
    entry = cache.get(customer_id)
    if entry is not None and time.time() - entry[0] < TTL_SECONDS:
        return entry[1]                 # fresh enough: skip the slow call
    value = slow_lookup(customer_id)
    cache[customer_id] = (time.time(), value)
    return value

for attempt in (1, 2):
    start = time.perf_counter()
    cached_lookup(42)
    print(f"call {attempt}: {time.perf_counter() - start:.3f} s")
