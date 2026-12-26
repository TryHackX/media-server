-- Which folders of a source a scan looked at; NULL is all of it.
ALTER TABLE catalog_scans
  ADD COLUMN part VARCHAR(500) NULL DEFAULT NULL AFTER root_id
