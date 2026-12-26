-- A link for a guest may open one film or one track (`item`, a row of media_items), not only a folder or a playlist.
ALTER TABLE guest_links DROP CONSTRAINT chk_guest_links_kind
-- migrate:split
ALTER TABLE guest_links ADD CONSTRAINT chk_guest_links_target CHECK (target_kind IN ('directory', 'collection', 'item'))
