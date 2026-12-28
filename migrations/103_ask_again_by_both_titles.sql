UPDATE media_title_lookups
SET status = 'pending'
WHERE status IN ('none', 'review')
  AND source <> 'manual'
  AND decided_at IS NULL
  AND (query_title LIKE '% - %' OR query_title LIKE '% – %' OR query_title LIKE '% — %')
