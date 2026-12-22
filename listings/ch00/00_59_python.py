def predict_minutes(distance_km: float, w: float, b: float) -> float:
    return w * distance_km + b

print(predict_minutes(5, w=3.0, b=11.0))
print(predict_minutes(5, w=4.0, b=11.0))
