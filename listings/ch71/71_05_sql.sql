SELECT step,
       attributes->'pinned_ids' ? :item_id  AS pinned,
       EXISTS (SELECT 1 FROM jsonb_array_elements(attributes->'included') e
               WHERE e->>0 = :item_id)       AS included,
       EXISTS (SELECT 1 FROM jsonb_array_elements(attributes->'dropped') d
               WHERE d->>0 = :item_id)       AS dropped
FROM agent_spans
WHERE run_id = :run_id AND kind = 'context'
ORDER BY step;
