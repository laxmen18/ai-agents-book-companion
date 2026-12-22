for p in (0.90, 0.95, 0.99):
    row = [f"{p ** steps:6.1%}" for steps in (5, 20, 50)]
    print(f"per-step {p:.2f}:", "  ".join(row))
print(f"0.95 ** 20 = {0.95 ** 20:.4f}")
