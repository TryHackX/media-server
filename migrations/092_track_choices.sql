-- The sound and the subtitles an account chose in a folder of films, so the next episode starts with the same.
CREATE TABLE IF NOT EXISTS user_track_choices (
  user_id BIGINT UNSIGNED NOT NULL,
  directory_id BIGINT UNSIGNED NOT NULL,
  audio_json JSON NULL,
  subtitles_json JSON NULL,
  updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (user_id, directory_id),
  KEY ix_track_choices_directory (directory_id),
  CONSTRAINT fk_track_choices_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_track_choices_directory FOREIGN KEY (directory_id) REFERENCES media_directories (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
