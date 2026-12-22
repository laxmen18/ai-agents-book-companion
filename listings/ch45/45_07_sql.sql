-- What did we believe on 2026-03-05 about the state of the world on 2026-03-03?
SELECT * FROM facts
WHERE subject = $1 AND predicate = $2
  AND valid_from <= '2026-03-03' AND (valid_to IS NULL OR valid_to > '2026-03-03')
  AND tx_from    <= '2026-03-05' AND (tx_to    IS NULL OR tx_to    > '2026-03-05');
