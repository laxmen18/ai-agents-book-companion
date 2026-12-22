import math

def wilson(passes, trials, z=1.96):
    p_hat = passes / trials
    center = (p_hat + z**2 / (2 * trials)) / (1 + z**2 / trials)
    half = (z / (1 + z**2 / trials)) * math.sqrt(
        p_hat * (1 - p_hat) / trials + z**2 / (4 * trials**2))
    return center - half, center + half

for passes, trials in ((14, 20), (140, 200)):
    low, high = wilson(passes, trials)
    print(f"{passes} of {trials}: {low:.3f} to {high:.3f}")
