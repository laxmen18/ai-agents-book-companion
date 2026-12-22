points = [(1, 14), (2, 17), (4, 22), (6, 29), (8, 35)]  # (km, minutes)

def loss(w, b):
    return sum((w * x + b - y) ** 2 for x, y in points) / len(points)

w, b, nudge = 0.0, 0.0, 0.01
for _ in range(5000):
    for dw, db in [(nudge, 0), (-nudge, 0), (0, nudge), (0, -nudge)]:
        if loss(w + dw, b + db) < loss(w, b):
            w, b = w + dw, b + db

print(f"w = {w:.2f} minutes per km, b = {b:.2f} minutes")
print(f"loss = {loss(w, b):.3f}")
print(f"a 5 km delivery: about {w * 5 + b:.0f} minutes")
