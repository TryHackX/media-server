<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What to offer when a film ends, and which episode follows. */
final class NextUp
{
    /** How many folders with something finished in them a "what next" pass looks into, and how much of each it reads. */
    private const CONTINUE_FOLDERS = 24;
    private const CONTINUE_FOLDER_FILES = 400;
    /** How short a neighbour may be and still be offered, against the file just finished. */
    private const CONTINUE_LENGTH_RATIO = 0.5;
    /** How far back "lately" reaches when counting what the house is playing. */
    private const POPULAR_WINDOW_DAYS = 30;

    private readonly MediaItem $files;

    public function __construct(private readonly PDO $database)
    {
        $this->files = new MediaItem($database);
    }

    /**
     * What to offer when a film reaches its end.
     *
     * @return array{next:array<string,mixed>|null,suggestions:array<int,array<string,mixed>>}
     */
    public function upNext(Identity $identity, int $mediaItemId, int $limit = 8): array
    {
        if ($mediaItemId < 1 || $limit < 1 || $limit > 24) {
            throw new BridgeRequestException();
        }
        $statement = $this->database->prepare(
            "SELECT mi.id, mi.root_id, mi.directory_hash, mi.duration_ms, mr.media_kind AS root_kind
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE mi.id = :id AND mi.deleted_at IS NULL AND mi.media_kind = 'video'
               AND mi.catalog_status = 'ready'
               AND mr.media_kind IN ('movies', 'mixed')
             LIMIT 1"
        );
        $statement->execute(['id' => $mediaItemId]);
        $current = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($current) || $current['directory_hash'] === null) {
            return ['next' => null, 'suggestions' => []];
        }
        $access = ['music' => false, 'movies' => true];
        $siblings = $this->folderFiles($identity, (int) $current['root_id'], (string) $current['directory_hash']);
        $ordered = self::seriesOrder($siblings);
        $next = null;
        if ($ordered !== null) {
            $position = array_search($mediaItemId, array_column($ordered, 'id'), true);
            $following = $position === false ? null : EpisodeOrder::after($ordered, $position);
            $next = $following === null ? null : (int) $ordered[$following]['id'];
        }
        // Suggestions: the rest of this folder first (it is what the viewer is
        // already in), then whatever the household has been playing.
        if ($ordered !== null) {
            // A series is watched in order, so it is offered in order: what is still ahead, ascending (the episode
            // right after this one is `next`, above), then the episodes behind, then whatever in the folder carries
            // no number.
            $position = array_search($mediaItemId, array_column($ordered, 'id'), true);
            $numbered = array_fill_keys(array_map(static fn (array $row): int => (int) $row['id'], $ordered), true);
            $fromFolder = array_merge(
                $position === false ? $ordered : array_slice($ordered, $position + 1),
                $position === false ? [] : array_slice($ordered, 0, $position),
                array_values(array_filter($siblings, static fn (array $row): bool => !isset($numbered[(int) $row['id']])))
            );
        } else {
            $fromFolder = $siblings;
            shuffle($fromFolder);
        }
        $fromFolder = array_values(array_filter(
            $fromFolder,
            static fn (array $row): bool => (int) $row['id'] !== $mediaItemId && (int) $row['id'] !== $next
        ));
        $ids = array_slice(array_map(static fn (array $row): int => (int) $row['id'], $fromFolder), 0, $limit);
        $fill = static function (array $entries) use (&$ids, $limit, $mediaItemId, $next): void {
            foreach ($entries as $entry) {
                $id = (int) $entry['item']['id'];
                if ($id !== $mediaItemId && $id !== $next && !in_array($id, $ids, true)) {
                    $ids[] = $id;
                }
                if (count($ids) >= $limit) {
                    return;
                }
            }
        };
        if (count($ids) < $limit) {
            $fill($this->popular($identity, $access, $limit));
        }
        // A film alone in its folder, on an account that has already played what
        // the house is playing, would otherwise end on an empty screen.
        if (count($ids) < $limit) {
            $fill($this->wellRatedUnseen($identity, $limit));
        }
        $wanted = $next === null ? $ids : array_merge([$next], $ids);
        $items = $wanted === [] ? [] : $this->files->itemsById($identity, $wanted);
        // Each opens where this account left it, as from its card in the library.
        $placed = MediaItem::withSavedPositions($this->database, $identity, array_map(static fn (array $entry): array => $entry['item'], $items));
        foreach ($placed as $id => $item) {
            $items[$id]['item'] = $item;
        }
        return [
            'next' => $next === null ? null : ($items[$next] ?? null),
            'suggestions' => array_values(array_filter(array_map(
                static fn (int $id): ?array => $items[$id] ?? null,
                $ids
            ))),
        ];
    }

    /**
     * Films this account has not opened, those the house rated best first.
     *
     * @return array<int, array<string, mixed>>
     */
    private function wellRatedUnseen(Identity $identity, int $limit): array
    {
        $statement = $this->database->prepare(
            MediaItem::itemSelect('md.id AS directory_id') . "
                INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                LEFT JOIN media_directories md
                       ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
              WHERE mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'
                AND mi.media_kind = 'video'
                AND mr.media_kind IN ('movies', 'mixed')
                AND mi.duration_ms >= 2400000
                AND ps.last_played_at IS NULL
              ORDER BY COALESCE(ra.avg_rating, 0) DESC, COALESCE(mpt.play_count, 0) DESC, mi.id
              LIMIT :row_limit"
        );
        Input::bindIdentity($statement, $identity);
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->execute();
        return array_map(
            static fn (array $row): array => [
                'item' => MediaItem::publicItem($row),
                'directory_id' => $row['directory_id'] === null ? null : (int) $row['directory_id'],
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * The folder's files in running order, or null when it is not a series.
     *
     * @param array<int, array<string, mixed>> $siblings
     * @return array<int, array<string, mixed>>|null
     */
    private static function seriesOrder(array $siblings): ?array
    {
        $names = array_map(static fn (array $row): string => (string) $row['relative_path'], $siblings);
        if (EpisodeOrder::scheme($names) === null) {
            return null;
        }
        $ranked = [];
        foreach ($siblings as $row) {
            $parsed = EpisodeOrder::parse((string) $row['relative_path']);
            if ($parsed !== null) {
                $ranked[] = $row + ['rank' => EpisodeOrder::rank($parsed)];
            }
        }
        usort($ranked, static fn (array $a, array $b): int => [$a['rank'], (string) $a['relative_path']] <=> [$b['rank'], (string) $b['relative_path']]);
        return $ranked;
    }

    /**
     * What the household has been playing lately, that this account has not.
     *
     * @param array{music:bool,movies:bool} $access
     * @return array<int, array<string, mixed>>
     */
    private function popular(Identity $identity, array $access, int $limit): array
    {
        $open = array_keys(array_filter($access));
        if ($open === []) {
            return [];
        }
        $librarySql = '(' . implode(' OR ', array_map(LibraryRules::filesSql(...), $open)) . ')';
        $statement = $this->database->prepare(
            MediaItem::itemSelect('recent.listeners, md.id AS directory_id') . "
                INNER JOIN (
                  SELECT ps.media_item_id, COUNT(DISTINCT ps.user_id) AS listeners
                  FROM playback_stats ps
                  WHERE ps.last_played_at >= DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :window_days DAY)
                    AND ps.user_id <> :excluded_user_id
                  GROUP BY ps.media_item_id
                ) recent ON recent.media_item_id = mi.id
                INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                LEFT JOIN media_directories md
                       ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
              WHERE mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'
                AND {$librarySql}
                AND ps.last_played_at IS NULL
              ORDER BY recent.listeners DESC, COALESCE(mpt.play_count, 0) DESC, mi.id
              LIMIT :row_limit"
        );
        Input::bindIdentity($statement, $identity);
        $statement->bindValue(':window_days', self::POPULAR_WINDOW_DAYS, PDO::PARAM_INT);
        $statement->bindValue(':excluded_user_id', $identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->execute();
        return array_map(
            static fn (array $row): array => [
                'item' => MediaItem::publicItem($row),
                'listeners' => (int) $row['listeners'],
                'directory_id' => $row['directory_id'] === null ? null : (int) $row['directory_id'],
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * What to watch after the films the account finished, one answer per folder: the next episode of a series, unless one
     * is left part-way, or else another untouched film from the same folder.
     *
     * @param array<int, true> $declined ids of the files the account asked not to be offered
     * @return list<array{id:int,reason:string,after:array{id:int,title:string},last_played_at:string|null}>
     */
    public function nextEpisodePicks(Identity $identity, int $limit, array $declined, string $seed): array
    {
        $picks = [];
        foreach ($this->recentlyFinished($identity) as $row) {
            if (count($picks) >= $limit) {
                break;
            }
            $siblings = $this->folderFiles($identity, (int) $row['root_id'], (string) $row['directory_hash']);
            if (array_intersect_key($declined, array_column($siblings, 'id', 'id')) !== []) {
                continue;
            }
            $pick = self::chooseNext($siblings, (int) $row['id'], $row['duration_ms'] === null ? null : (int) $row['duration_ms'], $seed);
            if ($pick !== null) {
                $picks[$pick['id']] = $pick + [
                    'after' => ['id' => (int) $row['id'], 'title' => (string) $row['title']],
                    'last_played_at' => BridgeTime::iso($row['played_unix']),
                ];
            }
        }
        return array_values($picks);
    }

    /**
     * Films the account has seen through: either the player reported `complete` (which zeroes the position) or it was
     * left past the ceiling.
     *
     * @return array<int, array<string, mixed>>
     */
    private function recentlyFinished(Identity $identity): array
    {
        $statement = $this->database->prepare(
            "SELECT finished.* FROM (
             SELECT mi.id, mi.root_id, mi.directory_hash, mi.duration_ms,
                    COALESCE(mo.title, mi.title) AS title, ps.last_played_at,
                    UNIX_TIMESTAMP(ps.last_played_at) AS played_unix,
                    ROW_NUMBER() OVER (PARTITION BY mi.root_id, mi.directory_hash ORDER BY ps.last_played_at DESC, mi.id DESC) AS place
             FROM playback_stats ps
             INNER JOIN media_items mi ON mi.id = ps.media_item_id
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE ps.user_id = :user_id
               AND ps.last_played_at IS NOT NULL
               AND ps.continue_hidden_at IS NULL
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND mi.media_kind = 'video'
               AND mi.directory_hash IS NOT NULL
               AND mr.media_kind IN ('movies', 'mixed')
               AND (
                     (ps.play_count > 0 AND ps.last_position_ms = 0)
                     OR (mi.duration_ms > 0 AND ps.last_position_ms > mi.duration_ms * :position_ceiling)
                   )
             ) finished WHERE finished.place = 1
             ORDER BY finished.last_played_at DESC
             LIMIT :row_limit"
        );
        $statement->bindValue(':user_id', $identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':position_ceiling', LibraryRules::SEEN);
        $statement->bindValue(':row_limit', self::CONTINUE_FOLDERS, PDO::PARAM_INT);
        $statement->execute();
        return $statement->fetchAll(PDO::FETCH_ASSOC);
    }

    /**
     * Every film in one folder, and what each is to this account: `new` (never opened, or barely), `begun` (waiting to be
     * carried on with) or `seen` (to the end, or taken off that shelf).
     *
     * @return array<int, array<string, mixed>>
     */
    private function folderFiles(Identity $identity, int $rootId, string $directoryHash): array
    {
        $statement = $this->database->prepare(
            "SELECT mi.id, mi.relative_path, mi.duration_ms,
                    CASE WHEN ps.last_played_at IS NULL OR ps.last_position_ms BETWEEN 1 AND mi.duration_ms * " . LibraryRules::BEGUN . " THEN 'new'
                         WHEN ps.continue_hidden_at IS NULL AND " . LibraryRules::unfinishedSql() . " THEN 'begun'
                         ELSE 'seen' END AS state
             FROM media_items mi
             LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = :user_id
             WHERE mi.root_id = :root_id
               AND mi.directory_hash = :directory_hash
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND mi.media_kind = 'video'
             ORDER BY mi.relative_path
             LIMIT :row_limit"
        );
        $statement->bindValue(':user_id', $identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':root_id', $rootId, PDO::PARAM_INT);
        $statement->bindValue(':directory_hash', $directoryHash, PDO::PARAM_LOB);
        $statement->bindValue(':row_limit', self::CONTINUE_FOLDER_FILES, PDO::PARAM_INT);
        $statement->execute();
        return $statement->fetchAll(PDO::FETCH_ASSOC);
    }

    /**
     * The one file worth offering next out of a folder, or null when there is none.
     *
     * @param array<int, array<string, mixed>> $siblings
     * @param int|null $watchedDuration length of the file just finished, when known
     * @param string $seed makes "another film from this folder" the same film for the same seed
     * @return array{id:int,reason:string}|null
     */
    private static function chooseNext(array $siblings, int $currentId, ?int $watchedDuration, string $seed): ?array
    {
        $ordered = self::seriesOrder($siblings);
        if ($ordered !== null) {
            $place = array_search($currentId, array_column($ordered, 'id'), true);
            for ($place = $place === false ? 0 : EpisodeOrder::after($ordered, $place); $place !== null; $place = EpisodeOrder::after($ordered, $place)) {
                if ($ordered[$place]['state'] !== 'seen') {
                    // One left part-way waits among what to carry on with, and those behind it wait for it.
                    return $ordered[$place]['state'] === 'begun' ? null : ['id' => (int) $ordered[$place]['id'], 'reason' => 'episode'];
                }
            }
            // The season is over: something else from the folder rather than nothing.
        }
        $untouched = array_filter($siblings, static fn (array $row): bool => (int) $row['id'] !== $currentId && $row['state'] === 'new');
        // No running order to follow, so length is the only thing that separates a sequel from the bonus feature
        // sitting beside it.
        $floor = $watchedDuration === null ? 0 : (int) ($watchedDuration * self::CONTINUE_LENGTH_RATIO);
        $comparable = array_values(array_filter(
            $untouched,
            static fn (array $row): bool => $floor === 0
                || ($row['duration_ms'] !== null && (int) $row['duration_ms'] >= $floor)
        ));
        if ($comparable === []) {
            return null;
        }
        $chosen = null;
        $lowest = null;
        foreach ($comparable as $row) {
            $weight = [crc32($seed . '-' . $row['id']), (int) $row['id']];
            if ($lowest === null || $weight < $lowest) {
                $lowest = $weight;
                $chosen = (int) $row['id'];
            }
        }
        return ['id' => (int) $chosen, 'reason' => 'folder'];
    }
}
