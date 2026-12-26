<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What goes on the shelves of the start page that follow from what the account and the house did. */
final class HomePicks
{
    private const RECENT_DAYS = 90;
    /** How many of the newest files "recently added" reads before it groups them. */
    private const RECENT_SCAN_ROWS = 3000;
    private const POPULAR_DAYS = 30;

    /** @param array{music:bool,movies:bool} $access libraries the caller may open (Access::accessibleLibraries) */
    public function __construct(
        private readonly PDO $database,
        private readonly Identity $identity,
        private readonly array $access,
        private readonly string $daySeed,
        private readonly HomeDismissals $declined,
        private readonly HomeCards $cards
    ) {
    }

    /**
     * Files of one library left part-way, newest first; for music the long recordings come before the songs (a set
     * stopped half-way is unfinished business, a song stopped half-way mostly is not).
     *
     * @return list<array<string, mixed>>
     */
    public function continuePicks(string $library, int $limit): array
    {
        $order = $library === 'music'
            ? '(mi.duration_ms >= ' . LibraryRules::LONG_FORM_MS . ') DESC, ps.last_played_at DESC'
            : 'ps.last_played_at DESC';
        $statement = $this->database->prepare(
            "SELECT mi.id, mi.duration_ms, ps.last_position_ms, UNIX_TIMESTAMP(ps.last_played_at) AS played_unix
               FROM playback_stats ps
               INNER JOIN media_items mi ON mi.id = ps.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
              WHERE ps.user_id = :user_id
                AND ps.last_played_at IS NOT NULL
                AND ps.continue_hidden_at IS NULL
                AND mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'
                AND " . LibraryRules::filesSql($library) . "
                AND mi.duration_ms > 0
                AND " . LibraryRules::unfinishedSql() . "
              ORDER BY {$order}, mi.id DESC
              LIMIT :row_limit"
        );
        $statement->bindValue(':user_id', $this->identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':row_limit', $limit + 1, PDO::PARAM_INT);
        $statement->execute();
        return array_map(static function (array $row) use ($library): array {
            $duration = (int) $row['duration_ms'];
            $position = (int) $row['last_position_ms'];
            return [
                'id' => (int) $row['id'],
                'position_ms' => $position,
                'progress' => round($position / $duration, 3),
                'remaining_ms' => max(0, $duration - $position),
                'last_played_at' => BridgeTime::iso($row['played_unix']),
            ] + ($library === 'music' ? ['long_form' => $duration >= LibraryRules::LONG_FORM_MS] : []);
        }, $statement->fetchAll(PDO::FETCH_ASSOC));
    }

    /**
     * Films that arrived lately.
     *
     * @return list<array<string, mixed>>
     */
    public function recentMoviePicks(int $limit): array
    {
        $declinedFolders = $this->declined->dismissedIds('folder');
        $declinedItems = $this->declined->dismissedIds('item');
        $statement = $this->database->prepare(
            "SELECT mi.id, mi.root_id, mi.directory_hash, mi.relative_path,
                    md.id AS directory_id, (md.parent_path_hash IS NULL) AS at_top,
                    UNIX_TIMESTAMP(mi.created_at) AS added_unix
               FROM media_items mi
               LEFT JOIN media_directories md
                      ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
              WHERE " . $this->recentSql('movies')
        );
        $statement->execute();
        // By folder. Films loose at the top of the library share no folder
        // worth the name, so each of those stands alone.
        $byFolder = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $alone = $row['directory_id'] === null || (int) $row['at_top'] === 1;
            $byFolder[$alone ? 'item:' . $row['id'] : 'folder:' . $row['directory_id']][] = $row;
        }
        $picks = [];
        foreach ($byFolder as $rows) {
            $names = array_map(static fn (array $row): string => (string) $row['relative_path'], $rows);
            if (count($rows) < 2 || EpisodeOrder::scheme($names) === null) {
                foreach ($rows as $row) {
                    $picks[] = [
                        'id' => (int) $row['id'],
                        'added_unix' => (float) $row['added_unix'],
                        'newest_id' => (int) $row['id'],
                        'added_count' => 1,
                    ];
                }
                continue;
            }
            // The card starts where the viewer would: at the earliest of the new episodes.
            $first = null;
            $firstKey = null;
            foreach ($rows as $row) {
                $parsed = EpisodeOrder::parse((string) $row['relative_path']);
                $key = [$parsed === null ? PHP_INT_MAX : EpisodeOrder::rank($parsed), (string) $row['relative_path']];
                if ($firstKey === null || $key < $firstKey) {
                    $firstKey = $key;
                    $first = $row;
                }
            }
            $picks[] = [
                'id' => (int) $first['id'],
                'added_unix' => max(array_map(static fn (array $row): float => (float) $row['added_unix'], $rows)),
                'newest_id' => max(array_map(static fn (array $row): int => (int) $row['id'], $rows)),
                'added_count' => count($rows),
                'directory' => [(int) $first['directory_id'], (int) $first['root_id'], (string) $first['directory_hash']],
            ];
        }
        usort($picks, static fn (array $a, array $b): int => [$b['added_unix'], $b['newest_id']] <=> [$a['added_unix'], $a['newest_id']]);
        $kept = [];
        foreach ($picks as $pick) {
            $declined = isset($pick['directory'])
                ? isset($declinedFolders[$pick['directory'][0]])
                : isset($declinedItems[$pick['id']]);
            if ($declined) {
                continue;
            }
            $kept[] = $pick;
            if (count($kept) > $limit) {
                break;
            }
        }
        $folders = [];
        $pairs = [];
        foreach ($kept as $pick) {
            if (isset($pick['directory'])) {
                $pairs[] = [$pick['directory'][1], $pick['directory'][2]];
            }
        }
        foreach ($this->cards->folderFacts($pairs, 'movies') as $folder) {
            $folders[$folder['id']] = $folder;
        }
        return array_map(static function (array $pick) use ($folders): array {
            $folder = isset($pick['directory']) ? ($folders[$pick['directory'][0]] ?? null) : null;
            return [
                'id' => $pick['id'],
                'added_at' => BridgeTime::iso($pick['added_unix']),
                'added_count' => $pick['added_count'],
            ] + ($folder !== null ? ['folder' => $folder] : []);
        }, $kept);
    }

    /**
     * Music that arrived lately, an album (a folder) at a time.
     *
     * @return list<array<string, mixed>>
     */
    public function recentMusicPicks(int $limit): array
    {
        $declinedFolders = $this->declined->dismissedIds('folder');
        $declinedItems = $this->declined->dismissedIds('item');
        $statement = $this->database->prepare(
            "SELECT mi.root_id, mi.directory_hash, (md.parent_path_hash IS NULL) AS at_top,
                    COUNT(*) AS added_count,
                    UNIX_TIMESTAMP(MAX(mi.created_at)) AS added_unix,
                    SUBSTRING_INDEX(GROUP_CONCAT(mi.id ORDER BY mi.relative_path SEPARATOR ','), ',', 1) AS first_id
               FROM (SELECT mi.id, mi.root_id, mi.directory_hash, mi.relative_path, mi.created_at
                       FROM media_items mi
                      WHERE " . $this->recentSql('music') . ") mi
               LEFT JOIN media_directories md
                      ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
              GROUP BY mi.root_id, mi.directory_hash, md.parent_path_hash,
                       CASE WHEN md.parent_path_hash IS NULL THEN mi.id ELSE 0 END
              ORDER BY MAX(mi.created_at) DESC, MAX(mi.id) DESC
              LIMIT :row_limit"
        );
        // Enough to fill the shelf even if everything declined so far were at the front.
        $statement->bindValue(
            ':row_limit',
            $limit + 1 + min(400, count($declinedFolders) + count($declinedItems)),
            PDO::PARAM_INT
        );
        $statement->execute();
        $picks = [];
        // The folders are looked up a batch at a time, and only as far as the
        // shelf still has room: usually that is the first batch.
        foreach (array_chunk($statement->fetchAll(PDO::FETCH_ASSOC), 30) as $batch) {
            $pairs = [];
            foreach ($batch as $row) {
                if ((int) $row['at_top'] === 0) {
                    $pairs[] = [(int) $row['root_id'], (string) $row['directory_hash']];
                }
            }
            $folders = [];
            foreach ($this->cards->folderFacts($pairs, 'music') as $folder) {
                $folders[$folder['pair']] = $folder;
            }
            foreach ($batch as $row) {
                $itemId = (int) $row['first_id'];
                $folder = (int) $row['at_top'] === 0
                    ? ($folders[(int) $row['root_id'] . ':' . $row['directory_hash']] ?? null)
                    : null;
                // One file in a folder of its own is offered as itself too.
                $asFolder = $folder !== null && $folder['item_count'] > 1;
                if ($asFolder ? isset($declinedFolders[$folder['id']]) : isset($declinedItems[$itemId])) {
                    continue;
                }
                $picks[] = [
                    'id' => $itemId,
                    'added_at' => BridgeTime::iso($row['added_unix']),
                    'added_count' => (int) $row['added_count'],
                ] + ($asFolder ? ['folder' => $folder] : []);
                if (count($picks) > $limit) {
                    break 2;
                }
            }
        }
        return $picks;
    }

    /**
     * The first unseen episode of a series the account liked an episode of, then unseen films in the genres of the films
     * it liked.
     *
     * @param array<int, true> $shown ids already on an earlier shelf
     * @return list<array<string, mixed>>
     */
    public function recommendedMoviePicks(int $limit, array $shown): array
    {
        $picks = [];
        $series = $this->database->prepare(
            "SELECT mi.root_id, mi.title_subject_hash, COUNT(*) AS liked,
                    MAX(CASE WHEN tl.status = 'matched' AND tl.matched_title IS NOT NULL AND tl.matched_title <> ''
                             THEN tl.matched_title ELSE tl.query_title END) AS label
               FROM user_ratings ur
               INNER JOIN media_items mi ON mi.id = ur.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               INNER JOIN media_title_lookups tl
                       ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash AND tl.is_episode = 1
              WHERE ur.user_id = :user_id
                AND (ur.favorite = 1 OR ur.rating >= 4)
                AND " . LibraryRules::filesSql('movies') . "
                AND mi.deleted_at IS NULL
                -- declining one suggested episode declines the series
                AND NOT EXISTS (
                      SELECT 1 FROM home_dismissals hd
                       INNER JOIN media_items declined ON declined.id = hd.subject_id
                       WHERE hd.user_id = :declining_user AND hd.subject_kind = 'item'
                         AND declined.root_id = mi.root_id AND declined.title_subject_hash = mi.title_subject_hash)
              GROUP BY mi.root_id, mi.title_subject_hash
              ORDER BY liked DESC, label, mi.root_id, mi.title_subject_hash
              LIMIT 12"
        );
        $series->execute(['user_id' => $this->identity->userId, 'declining_user' => $this->identity->userId]);
        foreach ($series->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $episodes = $this->database->prepare(
                "SELECT mi.id, mi.relative_path, ps.media_item_id IS NOT NULL AS seen
                   FROM media_items mi
                   LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = :user_id
                  WHERE mi.root_id = :root_id AND mi.title_subject_hash = :subject
                    AND mi.media_kind = 'video' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                  LIMIT 2000"
            );
            $episodes->bindValue(':user_id', $this->identity->userId, PDO::PARAM_INT);
            $episodes->bindValue(':root_id', (int) $row['root_id'], PDO::PARAM_INT);
            $episodes->bindValue(':subject', (string) $row['title_subject_hash'], PDO::PARAM_LOB);
            $episodes->execute();
            [$ordered] = RandomDraw::runningOrder($episodes->fetchAll(PDO::FETCH_ASSOC));
            // An episode seen in one version is seen, whatever other files of it there are.
            $seen = array_column(array_filter($ordered, static fn (array $episode): bool => (int) $episode['seen'] === 1 && $episode['rank'] !== PHP_INT_MAX), 'rank', 'rank');
            $first = null;
            foreach ($ordered as $episode) {
                if ((int) $episode['seen'] === 0 && !isset($seen[$episode['rank']])) {
                    $first = (int) $episode['id'];
                    break;
                }
            }
            if ($first !== null && !isset($shown[$first])) {
                $shown[$first] = true;
                $picks[] = ['id' => $first, 'because' => ['type' => 'series', 'label' => (string) $row['label'], 'label_en' => null]];
            }
            if (count($picks) > $limit) {
                return $picks;
            }
        }

        $liked = $this->database->prepare(
            "SELECT mg.id, mg.name_pl, mg.name_en, COUNT(*) AS liked
               FROM user_ratings ur
               INNER JOIN media_items mi ON mi.id = ur.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               INNER JOIN media_item_genres mig ON mig.media_item_id = mi.id
               INNER JOIN media_genres mg ON mg.id = mig.genre_id
              WHERE ur.user_id = :user_id
                AND (ur.favorite = 1 OR ur.rating >= 4)
                AND " . LibraryRules::filesSql('movies') . "
                AND mi.deleted_at IS NULL
              GROUP BY mg.id, mg.name_pl, mg.name_en
              ORDER BY liked DESC, mg.name_pl, mg.id
              LIMIT 6"
        );
        $liked->execute(['user_id' => $this->identity->userId]);
        $genres = [];
        $genreIds = [];
        foreach ($liked->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $genreIds[] = (int) $row['id'];
            $genres[] = ['label' => (string) $row['name_pl'], 'label_en' => (string) $row['name_en']];
        }
        if ($genres === []) {
            return $picks;
        }
        // Whole numbers of our own reading, so they are written into the statement: the same list is needed twice,
        // and FIELD() compares bound parameters as text.
        $idList = implode(', ', $genreIds);
        $candidates = $this->database->prepare(
            "SELECT mi.id, FIELD(mig.genre_id, {$idList}) AS slot" . self::unheardFrom(
                'movies',
                'INNER JOIN media_item_genres mig ON mig.media_item_id = mi.id
                 LEFT JOIN media_title_lookups tl ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash'
            ) . "
                AND mig.genre_id IN ({$idList})
                AND mi.duration_ms >= " . RandomDraw::FEATURE_MS . "
                AND COALESCE(tl.is_episode, 0) = 0
              ORDER BY MD5(CONCAT(?, '-', mi.id)), mi.id
              LIMIT 400"
        );
        $candidates->execute([
            $this->identity->userId, $this->identity->userId, $this->identity->userId, $this->daySeed,
        ]);
        $byGenre = self::roundRobin($candidates->fetchAll(PDO::FETCH_ASSOC), count($genres), 3, $limit + 1 - count($picks), $shown);
        foreach ($byGenre as $pick) {
            $picks[] = ['id' => $pick['id'], 'because' => ['type' => 'genre'] + $genres[$pick['slot']]];
        }
        return $picks;
    }

    /**
     * Unplayed tracks by the artists — then in the genres — of what the account marked favourite or rated four stars and
     * up.
     *
     * @param array<int, true> $shown ids already on an earlier shelf
     * @return list<array<string, mixed>>
     */
    public function recommendedMusicPicks(int $limit, array $shown): array
    {
        $liked = $this->database->prepare(
            "SELECT mi.artist AS label, COUNT(*) AS liked
               FROM user_ratings ur
               INNER JOIN media_items mi ON mi.id = ur.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
              WHERE ur.user_id = :user_id
                AND (ur.favorite = 1 OR ur.rating >= 4)
                AND " . LibraryRules::filesSql('music') . "
                AND mi.deleted_at IS NULL
                AND mi.artist IS NOT NULL AND mi.artist <> ''
              GROUP BY mi.artist
              ORDER BY liked DESC, mi.artist
              LIMIT 40"
        );
        $liked->execute(['user_id' => $this->identity->userId]);
        $artists = array_map(static fn (array $row): string => (string) $row['label'], $liked->fetchAll(PDO::FETCH_ASSOC));
        $picks = [];
        if ($artists !== []) {
            // Which liked artist a track answers is the database's call (FIELD), by the same collation that grouped
            // them above: to it "Abel" and "ABEL" are one artist, to PHP two.
            $marks = implode(', ', array_fill(0, count($artists), '?'));
            $candidates = $this->database->prepare(
                "SELECT mi.id, FIELD(mi.artist, {$marks}) AS slot" . self::unheardFrom('music') . "
                    AND mi.artist IN ({$marks})
                  ORDER BY MD5(CONCAT(?, '-', mi.id)), mi.id
                  LIMIT 600"
            );
            $candidates->execute([
                ...$artists,
                $this->identity->userId, $this->identity->userId, $this->identity->userId,
                ...$artists, $this->daySeed,
            ]);
            foreach (self::roundRobin($candidates->fetchAll(PDO::FETCH_ASSOC), count($artists), 2, $limit + 1, $shown) as $pick) {
                $picks[] = [
                    'id' => $pick['id'],
                    'because' => ['type' => 'artist', 'label' => $artists[$pick['slot']], 'label_en' => null],
                ];
            }
        }
        if (count($picks) > $limit) {
            return $picks;
        }
        // Not enough by artist: the genres the liked tracks are tagged with.
        $tag = "JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.genre'))";
        $likedGenres = $this->database->prepare(
            "SELECT {$tag} AS label, COUNT(*) AS liked
               FROM user_ratings ur
               INNER JOIN media_items mi ON mi.id = ur.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
              WHERE ur.user_id = :user_id
                AND (ur.favorite = 1 OR ur.rating >= 4)
                AND " . LibraryRules::filesSql('music') . "
                AND mi.deleted_at IS NULL
                AND {$tag} IS NOT NULL AND {$tag} <> ''
              GROUP BY label
              ORDER BY liked DESC, label
              LIMIT 5"
        );
        $likedGenres->execute(['user_id' => $this->identity->userId]);
        $genres = array_map(static fn (array $row): string => (string) $row['label'], $likedGenres->fetchAll(PDO::FETCH_ASSOC));
        if ($genres === []) {
            return $picks;
        }
        $marks = implode(', ', array_fill(0, count($genres), '?'));
        $candidates = $this->database->prepare(
            "SELECT mi.id, FIELD({$tag}, {$marks}) AS slot" . self::unheardFrom('music') . "
                AND {$tag} IN ({$marks})
              ORDER BY MD5(CONCAT(?, '-', mi.id)), mi.id
              LIMIT 300"
        );
        $candidates->execute([
            ...$genres,
            $this->identity->userId, $this->identity->userId, $this->identity->userId,
            ...$genres, $this->daySeed,
        ]);
        foreach ($picks as $pick) {
            $shown[$pick['id']] = true;
        }
        $byGenre = self::roundRobin($candidates->fetchAll(PDO::FETCH_ASSOC), count($genres), 3, $limit + 1 - count($picks), $shown);
        foreach ($byGenre as $pick) {
            $picks[] = [
                'id' => $pick['id'],
                'because' => ['type' => 'genre', 'label' => $genres[$pick['slot']], 'label_en' => null],
            ];
        }
        return $picks;
    }

    /**
     * What other accounts played lately and this one never opened.
     *
     * @return list<array<string, mixed>>
     */
    public function popularPicks(int $limit): array
    {
        $libraries = [];
        foreach (['music', 'movies'] as $library) {
            if ($this->access[$library]) {
                $libraries[] = LibraryRules::filesSql($library);
            }
        }
        if ($libraries === []) {
            return [];
        }
        $statement = $this->database->prepare(
            'SELECT mi.id, recent.listeners
               FROM (
                 SELECT ps.media_item_id, COUNT(DISTINCT ps.user_id) AS listeners
                   FROM playback_stats ps
                  WHERE ps.last_played_at >= DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL ' . self::POPULAR_DAYS . ' DAY)
                    AND ps.user_id <> :other_than AND ps.user_id NOT IN (' . PlaybackActions::UNCOUNTED_LISTENERS_SQL . ')
                  GROUP BY ps.media_item_id
               ) recent
               INNER JOIN media_items mi ON mi.id = recent.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               LEFT JOIN playback_stats own ON own.media_item_id = mi.id AND own.user_id = :user_id
               LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
               LEFT JOIN home_dismissals hd
                      ON hd.user_id = :declining_user AND hd.subject_kind = \'item\' AND hd.subject_id = mi.id
              WHERE mi.deleted_at IS NULL
                AND mi.catalog_status = \'ready\'
                AND (' . implode(' OR ', $libraries) . ')
                AND own.last_played_at IS NULL
                AND hd.user_id IS NULL
              ORDER BY recent.listeners DESC, COALESCE(mpt.play_count, 0) DESC, mi.id
              LIMIT :row_limit'
        );
        $statement->bindValue(':other_than', $this->identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':user_id', $this->identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':declining_user', $this->identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':row_limit', $limit + 1, PDO::PARAM_INT);
        $statement->execute();
        return array_map(
            static fn (array $row): array => ['id' => (int) $row['id'], 'listeners' => (int) $row['listeners']],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * One card per label per round, strongest label first, at most `$perLabel` of each: twelve suggestions "because you
     * like X" for one X is one suggestion made twelve times.
     *
     * @param list<array<string, mixed>> $candidates rows of `id` and `slot`: which label
     *        the row answers, counted from 1 in the labels' order of weight (SQL `FIELD()`)
     * @param int $labels how many labels there are
     * @param array<int, true> $shown ids to leave out
     * @return list<array{id:int,slot:int}> `slot` counted from 0
     */
    private static function roundRobin(array $candidates, int $labels, int $perLabel, int $wanted, array $shown): array
    {
        if ($wanted < 1 || $labels < 1) {
            return [];
        }
        $waiting = array_fill(0, $labels, []);
        foreach ($candidates as $row) {
            $slot = (int) $row['slot'] - 1;
            if (isset($waiting[$slot])) {
                $waiting[$slot][] = (int) $row['id'];
            }
        }
        $picks = [];
        for ($round = 0; $round < $perLabel; $round++) {
            for ($slot = 0; $slot < $labels; $slot++) {
                while ($waiting[$slot] !== []) {
                    $id = array_shift($waiting[$slot]);
                    if (!isset($shown[$id])) {
                        $shown[$id] = true;
                        $picks[] = ['id' => $id, 'slot' => $slot];
                        break;
                    }
                }
                if (count($picks) >= $wanted) {
                    return $picks;
                }
            }
        }
        return $picks;
    }

    /** FROM … WHERE for "files of this library the account has never played, not rated and not declined". */
    private static function unheardFrom(string $library, string $joins = ''): string
    {
        return "
               FROM media_items mi
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               {$joins}
               LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = ?
               LEFT JOIN user_ratings own ON own.media_item_id = mi.id AND own.user_id = ?
               LEFT JOIN home_dismissals hd ON hd.user_id = ? AND hd.subject_kind = 'item' AND hd.subject_id = mi.id
              WHERE " . LibraryRules::filesSql($library) . "
                AND mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'
                AND ps.media_item_id IS NULL
                AND own.media_item_id IS NULL
                AND hd.user_id IS NULL";
    }

    /** The newest files of a library, as many as "recently added" reads. */
    private function recentSql(string $library): string
    {
        $kinds = $library === 'movies' ? "'movies', 'mixed'" : "'music', 'mixed'";
        $roots = $this->database->query("SELECT id FROM media_roots WHERE is_enabled = 1 AND media_kind IN ({$kinds})")->fetchAll(PDO::FETCH_COLUMN);
        return "mi.media_kind = '" . ($library === 'movies' ? 'video' : 'audio') . "'
            AND mi.root_id IN (" . implode(', ', array_map('intval', [0, ...$roots])) . ")
            AND mi.deleted_at IS NULL
            AND mi.catalog_status = 'ready'
            AND mi.created_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL " . self::RECENT_DAYS . ' DAY)
            ORDER BY mi.created_at DESC, mi.id DESC
            LIMIT ' . self::RECENT_SCAN_ROWS;
    }
}
