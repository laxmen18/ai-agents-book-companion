class Reranker:
    """Batched cross-encoder scoring with a content-keyed cache."""

    def __init__(self, model, model_id: str, cache, batch_size: int = 32):
        self.model, self.model_id = model, model_id     # the id is in every key
        self.cache, self.batch_size = cache, batch_size

    def rank(self, query: str, cands: list[Chunk], top: int) -> list[Chunk]:
        keys = [self._key(query, c) for c in cands]
        cached = self.cache.get_many(keys)
        todo = [(k, c) for k, c in zip(keys, cands) if k not in cached]

        for batch in chunked(todo, self.batch_size):
            pairs = [(query, c.text) for _, c in batch]
            for (k, _), s in zip(batch, self.model.score(pairs)):
                cached[k] = s
        self.cache.put_many({k: cached[k] for k, _ in todo})

        scored = sorted(zip(cands, (cached[k] for k in keys)),
                        key=lambda p: p[1], reverse=True)
        return [c for c, _ in scored[:top]]

    def _key(self, query: str, c: Chunk) -> str:
        # Keyed on CONTENT, so an unchanged chunk keeps its score across runs.
        return sha256(f"{self.model_id}|{query}|{c.text}".encode()).hexdigest()
