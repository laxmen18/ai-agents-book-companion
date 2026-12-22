import math
import statistics

times_ms = [210, 230, 250, 260, 270, 290, 300, 320, 350, 4100]

def percentile(values, pct):
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))    # the "nearest rank" method
    return ordered[rank - 1]

print("mean  ", statistics.mean(times_ms))
print("median", statistics.median(times_ms))
print("p90   ", percentile(times_ms, 90))
print("p95   ", percentile(times_ms, 95))
print("mean without the slow one", statistics.mean(times_ms[:-1]))
