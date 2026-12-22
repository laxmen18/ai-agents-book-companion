from math import comb

def pass_at_k(n: int, c: int, k: int) -> float:
    # Probability that a random subset of k of the n runs has at least one success.
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)

def pass_hat_k(n: int, c: int, k: int) -> float:
    # Probability that a random subset of k of the n runs is all successes.
    if c < k:
        return 0.0
    return comb(c, k) / comb(n, k)
