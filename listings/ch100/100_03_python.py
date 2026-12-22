async def retrieve(self, principal: str, corpus: str, query: str,
                   k: int) -> list[Passage]:
    c = self.corpora[corpus]
    acl = await self.acl.principals_for(principal)         # groups, resolved now
    lexical, dense = await asyncio.gather(
        c.bm25.search(query, k=c.candidates, acl=acl),     # pre-filtered by ACL
        c.vectors.search(embed(query, c.embedder), k=c.candidates, acl=acl))
    fused = rrf([lexical, dense], k_rrf=60)[:c.rerank_depth]     # §47.5
    reranked = await self.reranker.rank(query, fused)            # §47.6, cached
    passages = [p for p in reranked if await self.acl.recheck(p, acl)][:k]  # §46.5.2
    return [p.with_envelope(source=p.uri, updated_at=p.updated_at,       # §48.2.1
                            perm_tags=p.acl_tags, score=p.score)
            for p in passages]
