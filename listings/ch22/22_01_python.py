def collisions(registry, threshold: float = 0.86) -> list[tuple[str, str, float]]:
    """Tool-name pairs close enough that the model will confuse them."""
    names = sorted(t.name for t in registry.all())
    vecs = embed([n.replace("_", " ") for n in names])
    out = []
    for i, j in combinations(range(len(names)), 2):
        s = cosine(vecs[i], vecs[j])
        if s >= threshold:
            out.append((names[i], names[j], round(s, 3)))
    return sorted(out, key=lambda r: -r[2])
