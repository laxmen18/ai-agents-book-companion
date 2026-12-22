def embed_for_storage(text: str, model) -> list[float]:
    v = np.asarray(model.embed(text), dtype=np.float32)
    n = np.linalg.norm(v)
    if n < 1e-8:                      # an all-zero embedding is a bug upstream
        raise DegenerateEmbedding(text[:80])
    return (v / n).tolist()
