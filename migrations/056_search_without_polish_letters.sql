-- What a search looks through, folded further: "zolw" finds "Żółw".
--
-- The collation takes "ó" for "o" and "ż" for "z", but "ł" is a letter of its own
-- to it, so whoever typed without Polish letters found nothing with an "ł" in it.
-- And a Mac writes "ó" in the name of a file as two characters, the letter and its
-- accent, which matched neither spelling. The marks go (between the quotes
-- below: U+0300…U+0303, U+0307, U+0308, U+030A…U+030C, U+0327, U+0328), "ł"
-- becomes "l", and LibraryBrowser folds what was typed the same way: one has to
-- match the other. The marks stand here as they are, because MariaDB stores a
-- column's formula written with X'CC81' wrongly.

ALTER TABLE media_items
  MODIFY COLUMN search_text TEXT GENERATED ALWAYS AS (
    REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
      LOWER(CONCAT_WS(' ', COALESCE(title, ''), relative_path, COALESCE(artist, ''), COALESCE(album, ''),
        COALESCE(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.audio.genre')), ''),
        COALESCE(JSON_UNQUOTE(JSON_EXTRACT(metadata_json, '$.audio.year')), ''))),
      '_', ' '), '-', ' '), '.', ' '), '/', ' '),
      '̀', ''), '́', ''), '̂', ''), '̃', ''), '̇', ''),
      '̈', ''), '̊', ''), '̋', ''), '̌', ''), '̧', ''), '̨', ''),
      'ł', 'l')
  ) STORED
-- migrate:split
ALTER TABLE media_metadata_overrides
  MODIFY COLUMN search_text TEXT GENERATED ALWAYS AS (
    REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
      LOWER(CONCAT_WS(' ', title, artist, album, genre, year)),
      '_', ' '), '-', ' '), '.', ' '), '/', ' '),
      '̀', ''), '́', ''), '̂', ''), '̃', ''), '̇', ''),
      '̈', ''), '̊', ''), '̋', ''), '̌', ''), '̧', ''), '̨', ''),
      'ł', 'l')
  ) STORED
