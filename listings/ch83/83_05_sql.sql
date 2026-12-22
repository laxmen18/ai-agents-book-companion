SELECT a.run_id, a.principal, a.at, d.doc_id
FROM audit_answers a
CROSS JOIN LATERAL jsonb_array_elements_text(a.provenance) AS d(doc_id)
JOIN docs ON docs.doc_id = d.doc_id AND docs.folder = :atlas_folder
WHERE a.tenant = :tenant
  AND a.at >= :since
  AND NOT EXISTS (SELECT 1 FROM folder_members m
                  WHERE m.folder = :atlas_folder
                    AND m.principal = a.principal
                    AND a.at BETWEEN m.valid_from AND COALESCE(m.valid_to, 'infinity'));
