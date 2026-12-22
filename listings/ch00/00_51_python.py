human_cost = 4.00                       # example price: a person handles a failed ticket
options = {"small model": (0.01, 0.70), "large model": (0.05, 0.85)}
for name, (model_cost, success) in options.items():
    expected = model_cost + (1 - success) * human_cost
    print(f"{name}: expected cost per ticket ${expected:.2f}")

attempt_cost, p_ok = 0.03, 0.60        # example: one attempt costs 3 cents, works 60%
expected_cost = sum(attempt_cost * (1 - p_ok) ** k for k in range(3))
print(f"up to 3 attempts: expected cost ${expected_cost:.4f}, "
      f"succeeds {1 - (1 - p_ok) ** 3:.1%} of the time")
