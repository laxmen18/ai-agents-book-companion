from scipy.stats import binom

n, p = 1000, 0.01
independent_tail = binom.sf(50, n, p)             # P(more than 50 fail, independent)

q = 0.001                                         # daily chance of the shared failure mode
mixture_mean = q * n + (1 - q) * n * p            # about 11 failures a day
mixture_tail = q + (1 - q) * independent_tail     # about 0.001

print(f"{independent_tail:.1e}")                  # about 2e-20
print(f"{mixture_mean:.1f}, {mixture_tail:.4f}")  # 11.0, 0.0010
