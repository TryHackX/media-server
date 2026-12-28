UPDATE media_title_lookups AS work
INNER JOIN (
  SELECT decided_at FROM media_title_lookups
  WHERE source = 'manual' AND status = 'matched' AND decided_at IS NOT NULL
  GROUP BY decided_at
  HAVING COUNT(*) > 1
) AS folder ON folder.decided_at = work.decided_at
SET work.external_id = NULL, work.external_url = NULL, work.matched_title = NULL, work.matched_year = NULL
WHERE work.source = 'manual' AND work.status = 'matched'
