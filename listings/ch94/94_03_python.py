import random

def peak_load(n_agents: int, strategy: str, base: float = 1.0, attempt: int = 3,
              window: float = 30.0, bins: float = 1.0) -> int:
    """Peak retries per second just after an outage, for one retry wave."""
    arrivals = []
    for _ in range(n_agents):
        if strategy == "fixed":
            t = window                                       # everyone at the same moment
        elif strategy == "exponential":
            t = window + base * 2 ** attempt                 # same moment, just later
        elif strategy == "full_jitter":
            t = window + random.uniform(0, base * 2 ** attempt)
        arrivals.append(int(t // bins))
    return max(arrivals.count(b) for b in set(arrivals))

# peak_load(1000, "fixed")        -> 1000 per second: five times capacity, fails again
# peak_load(1000, "exponential")  -> 1000 per second: backoff alone does not desynchronise
# peak_load(1000, "full_jitter")  -> about 125 to 150 per second: within capacity
