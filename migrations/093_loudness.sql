-- How loud a track is (loudness.py): what to add to play it at ReplayGain's level, in dB, and which version of the
-- file it was measured on. A version without a gain is a file that could not be measured.
ALTER TABLE media_items
  MODIFY COLUMN search_text TEXT GENERATED ALWAYS AS (
    REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
      LOWER(CONCAT_WS(' ', COALESCE(title, ''), relative_path, COALESCE(artist, ''), COALESCE(album, ''),
        COALESCE(CONVERT(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.audio.genre')) USING utf8mb4) COLLATE utf8mb4_unicode_ci, ''),
        COALESCE(CONVERT(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.audio.year')) USING utf8mb4) COLLATE utf8mb4_unicode_ci, ''))),
      '_', ' '), '-', ' '), '.', ' '), '/', ' '),
      '̀', ''), '́', ''), '̂', ''), '̃', ''), '̇', ''),
      '̈', ''), '̊', ''), '̋', ''), '̌', ''), '̧', ''), '̨', ''),
      'ł', 'l')
  ) STORED,
  ADD COLUMN loudness_gain DECIMAL(5,2) NULL,
  ADD COLUMN loudness_mtime_ns BIGINT UNSIGNED NULL
