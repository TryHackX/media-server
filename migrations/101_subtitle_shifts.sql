-- By how much an account moves the subtitles of a film, for a file made for another release of it.
CREATE TABLE IF NOT EXISTS user_subtitle_shifts (
  user_id BIGINT UNSIGNED NOT NULL,
  media_item_id BIGINT UNSIGNED NOT NULL,
  track_hash BINARY(32) NOT NULL,
  track_json JSON NOT NULL,
  shift_ms INT NOT NULL,
  updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (user_id, media_item_id, track_hash),
  KEY ix_subtitle_shifts_item (media_item_id),
  CONSTRAINT fk_subtitle_shifts_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_subtitle_shifts_item FOREIGN KEY (media_item_id) REFERENCES media_items (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
