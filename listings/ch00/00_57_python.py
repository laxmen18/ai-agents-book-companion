import math

def dot(a, b):
    return sum(x * y for x, y in zip(a, b))

def length(a):
    return math.sqrt(dot(a, a))

def cosine(a, b):
    return dot(a, b) / (length(a) * length(b))

refund = [3, 4]
for other in ([4, 3], [-4, 3], [6, 8], [-3, -4]):
    print(other, "dot", dot(refund, other), "cosine", round(cosine(refund, other), 2))

matrix = [[1, 2],
          [3, 4]]
print("matrix times [5, 6] =", [dot(row, [5, 6]) for row in matrix])
