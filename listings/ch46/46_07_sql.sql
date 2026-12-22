SELECT chunk_id, content
FROM chunks
WHERE tenant_id = $1
  AND acl_principals && $2::text[]     -- array overlap: the whole check
  AND embedding <=> $3 < $4
ORDER BY embedding <=> $3 LIMIT 20;
