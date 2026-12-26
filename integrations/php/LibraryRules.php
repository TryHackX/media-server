<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** What every list of the library agrees on: which files belong to it, and when one counts as begun, seen or a recording. */
final class LibraryRules
{
    /** Below this part of its length a file was barely opened, above the other it has been seen: a player closed during the credits never says so. */
    public const BEGUN = 0.02;
    public const SEEN = 0.95;
    /** Ten minutes: shorter audio is a song, and a song left halfway is nothing to come back to. */
    public const LONG_FORM_MS = 600000;

    /** What the whole house thinks of each file, to be joined on `ra.media_item_id = mi.id`. */
    public const RATINGS_SQL = '(SELECT media_item_id, AVG(rating) AS avg_rating, COUNT(rating) AS rating_count, SUM(favorite) AS favorite_count
                  FROM user_ratings GROUP BY media_item_id)';

    /** Files `mi` of a source `mr`: the audio of the music side or the video of the film side. A mixed source counts for both, split by what the file is. */
    public static function filesSql(string $library): string
    {
        return $library === 'movies'
            ? "(mr.media_kind IN ('movies', 'mixed') AND mi.media_kind = 'video')"
            : "(mr.media_kind IN ('music', 'mixed') AND mi.media_kind = 'audio')";
    }

    /** A play `ps` that stopped after the beginning of its file `mi` and before the end. */
    public static function unfinishedSql(): string
    {
        return 'ps.last_position_ms > 0 AND ps.last_position_ms BETWEEN mi.duration_ms * ' . self::BEGUN . ' AND mi.duration_ms * ' . self::SEEN;
    }
}
