-- An album plays and lists in its folder's own order unless somebody chooses another one.
UPDATE app_settings SET setting_value = 'path_asc' WHERE setting_key = 'music_sort' AND setting_value = 'title_asc'
-- migrate:split
-- When the queue was taken over: a device that comes back later than two minutes has nothing to stop.
ALTER TABLE playback_queues ADD COLUMN yielded_at TIMESTAMP(6) NULL DEFAULT NULL AFTER yielded_to
