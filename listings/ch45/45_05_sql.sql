WITH dense AS (
    SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> $1) AS rank
    FROM chunks
    WHERE tenant_id = $2 AND valid_to IS NULL
    ORDER BY embedding <=> $1 LIMIT 60
), sparse AS (
    SELECT chunk_id,
           row_number() OVER (ORDER BY ts_rank_cd(tsv, query) DESC) AS rank
    FROM chunks, websearch_to_tsquery('english', $3) query
    WHERE tenant_id = $2 AND valid_to IS NULL AND tsv @@ query
    ORDER BY ts_rank_cd(tsv, query) DESC LIMIT 60
)
SELECT c.chunk_id, c.content,
       COALESCE(1.0 / (60 + d.rank), 0) + COALESCE(1.0 / (60 + s.rank), 0) AS rrf
FROM chunks c
LEFT JOIN dense d USING (chunk_id)
LEFT JOIN sparse s USING (chunk_id)
WHERE d.chunk_id IS NOT NULL OR s.chunk_id IS NOT NULL
ORDER BY rrf DESC
LIMIT 20;
