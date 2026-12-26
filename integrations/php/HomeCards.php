<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What a card of the start page says about a file, a folder or a series. */
final class HomeCards
{
    private const GENRES_PER_CARD = 3;

    public function __construct(private readonly PDO $database, private readonly Identity $identity)
    {
    }

    /**
     * Everything a card shows about a file, for a set of ids, in two statements.
     *
     * @param list<int> $ids
     * @return array<int, array<string, mixed>> by item id
     */
    public function cards(array $ids): array
    {
        if ($ids === []) {
            return [];
        }
        $marks = implode(', ', array_fill(0, count($ids), '?'));
        $statement = $this->database->prepare(
            'SELECT ' . MediaItem::ITEM_COLUMNS . ",
                    mi.release_year,
                    md.id AS directory_id, md.preview_media_item_id, pmi.media_kind AS preview_kind,
                    tl.status AS lookup_status, tl.matched_title, tl.matched_year, tl.is_episode
               FROM media_items mi
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               LEFT JOIN media_directories md
                      ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
               LEFT JOIN media_items pmi ON pmi.id = md.preview_media_item_id AND pmi.deleted_at IS NULL
               LEFT JOIN media_title_lookups tl
                      ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash
               LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
               LEFT JOIN user_ratings ur ON ur.media_item_id = mi.id AND ur.user_id = ?
               LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = ?
               LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
               LEFT JOIN (
                 SELECT media_item_id, AVG(rating) AS avg_rating, COUNT(rating) AS rating_count,
                        SUM(favorite) AS favorite_count
                   FROM user_ratings WHERE media_item_id IN ({$marks}) GROUP BY media_item_id
               ) ra ON ra.media_item_id = mi.id
              WHERE mi.id IN ({$marks})
                AND mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'"
        );
        $statement->execute([$this->identity->userId, $this->identity->userId, ...$ids, ...$ids]);
        $rows = [];
        $videos = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $rows[(int) $row['id']] = $row;
            if ($row['media_kind'] === 'video') {
                $videos[] = (int) $row['id'];
            }
        }
        $genres = [];
        if ($videos !== []) {
            $videoMarks = implode(', ', array_fill(0, count($videos), '?'));
            $read = $this->database->prepare(
                "SELECT mig.media_item_id, mg.slug, mg.name_pl, mg.name_en
                   FROM media_item_genres mig
                   INNER JOIN media_genres mg ON mg.id = mig.genre_id
                  WHERE mig.media_item_id IN ({$videoMarks})
                  ORDER BY mig.media_item_id, mg.name_pl, mg.id"
            );
            $read->execute($videos);
            foreach ($read->fetchAll(PDO::FETCH_ASSOC) as $genre) {
                $itemId = (int) $genre['media_item_id'];
                if (count($genres[$itemId] ?? []) < self::GENRES_PER_CARD) {
                    $genres[$itemId][] = [
                        'slug' => (string) $genre['slug'],
                        'name_pl' => (string) $genre['name_pl'],
                        'name_en' => (string) $genre['name_en'],
                    ];
                }
            }
        }
        $cards = [];
        foreach ($rows as $id => $row) {
            $isVideo = $row['media_kind'] === 'video';
            $work = null;
            if ($isVideo) {
                // A series is what the catalogue matched as one — or what the file name says outright (S01E02, 1x02),
                // which no film's does by accident, so an unmatched series still reads as a series.
                $isSeries = (int) ($row['is_episode'] ?? 0) === 1 || self::namedEpisode((string) $row['relative_path']);
                $parsed = $isSeries ? EpisodeOrder::parse((string) $row['relative_path']) : null;
                $work = [
                    'title' => $row['lookup_status'] === 'matched' && is_string($row['matched_title']) && $row['matched_title'] !== ''
                        ? $row['matched_title']
                        : null,
                    'year' => $row['release_year'] !== null
                        ? (int) $row['release_year']
                        : ($row['lookup_status'] === 'matched' && $row['matched_year'] !== null ? (int) $row['matched_year'] : null),
                    'is_series' => $isSeries,
                    // Season 0 is how a bare episode number is read: no season is named.
                    'season' => $parsed !== null && $parsed['season'] > 0 ? $parsed['season'] : null,
                    'episode' => $parsed !== null ? $parsed['episode'] : null,
                    'genres' => $genres[$id] ?? [],
                ];
            }
            $covers = [];
            if (in_array($row['media_kind'], ['audio', 'image', 'video'], true)) {
                $covers[] = ['id' => $id, 'kind' => (string) $row['media_kind']];
            }
            if ($row['preview_media_item_id'] !== null && is_string($row['preview_kind'])
                && in_array($row['preview_kind'], ['audio', 'image', 'video'], true)
                && (int) $row['preview_media_item_id'] !== $id) {
                $covers[] = ['id' => (int) $row['preview_media_item_id'], 'kind' => $row['preview_kind']];
            }
            $cards[$id] = [
                'library' => $isVideo ? 'movies' : 'music',
                'item' => MediaItem::publicItem($row),
                'directory_id' => $row['directory_id'] === null ? null : (int) $row['directory_id'],
                'work' => $work,
                'preview_candidates' => $covers,
            ];
        }
        return $cards;
    }

    /**
     * One pick as the card the contract describes, or null when its file is gone since it was picked.
     *
     * @param array<string, mixed> $pick
     * @param array<int, array<string, mixed>> $cards
     * @return array<string, mixed>|null
     */
    public static function card(array $pick, array $cards): ?array
    {
        $base = $cards[(int) $pick['id']] ?? null;
        if ($base === null) {
            return null;
        }
        $folder = $pick['folder'] ?? null;
        unset($pick['folder'], $pick['id']);
        $covers = $base['preview_candidates'];
        if ($folder !== null) {
            // An album is drawn with the folder's own picture first.
            $covers = array_reverse($covers);
            unset($folder['first_item_id'], $folder['pair']);
        }
        return [
            'key' => $folder !== null ? 'folder:' . $folder['id'] : 'item:' . $base['item']['id'],
            'type' => $folder !== null ? 'folder' : 'item',
            'library' => $base['library'],
            'item' => $base['item'],
            'directory_id' => $base['directory_id'],
            'folder' => $folder,
            'work' => $base['work'],
            'preview_candidates' => $covers,
        ] + $pick;
    }

    /**
     * What a folder card says about the album or the season: how many files of the library's kind sit directly in it,
     * how long they run together, and — for music — the artist and the year when its tagged tracks agree.
     *
     * @param list<array{0:int,1:string}>|list<int> $folders (source, path hash) pairs, or directory ids
     * @param bool $byId how `$folders` names them
     * @return list<array<string, mixed>> each also carrying `pair` ("source:hash") and `first_item_id`
     */
    public function folderFacts(array $folders, string $library, bool $byId = false): array
    {
        $kind = $library === 'music' ? 'audio' : 'video';
        $artist = "NULLIF(COALESCE(mo.artist, mi.artist), '')";
        $year = "NULLIF(COALESCE(
                    mo.year,
                    JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.year')),
                    JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.year'))
                ), '')";
        $facts = [];
        foreach (array_chunk($folders, 40) as $chunk) {
            $condition = $byId
                ? 'md.id IN (' . implode(', ', array_fill(0, count($chunk), '?')) . ')'
                : implode(' OR ', array_fill(0, count($chunk), '(md.root_id = ? AND md.path_hash = ?)'));
            $statement = $this->database->prepare(
                "SELECT md.id, md.root_id, md.path_hash, md.name, md.relative_path, mr.display_name AS root_name,
                        COUNT(mi.id) AS item_count,
                        SUM(mi.duration_ms) AS duration_ms,
                        SUM(mi.id IS NOT NULL AND mi.duration_ms IS NULL) AS unknown_lengths,
                        COUNT(DISTINCT {$artist}) AS artists, MIN({$artist}) AS artist,
                        COUNT(DISTINCT {$year}) AS years, MIN({$year}) AS year,
                        SUBSTRING_INDEX(GROUP_CONCAT(mi.id ORDER BY mi.relative_path SEPARATOR ','), ',', 1) AS first_item_id
                   FROM media_directories md
                   INNER JOIN media_roots mr ON mr.id = md.root_id AND mr.is_enabled = 1
                   LEFT JOIN media_items mi
                          ON mi.root_id = md.root_id AND mi.directory_hash = md.path_hash
                         AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND mi.media_kind = '{$kind}'
                   LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
                  WHERE md.deleted_at IS NULL AND ({$condition})
                  GROUP BY md.id, md.root_id, md.path_hash, md.name, md.relative_path, mr.display_name"
            );
            $position = 1;
            foreach ($chunk as $folder) {
                if ($byId) {
                    $statement->bindValue($position++, (int) $folder, PDO::PARAM_INT);
                } else {
                    $statement->bindValue($position++, (int) $folder[0], PDO::PARAM_INT);
                    $statement->bindValue($position++, (string) $folder[1], PDO::PARAM_LOB);
                }
            }
            $statement->execute();
            foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
                $count = (int) $row['item_count'];
                $facts[] = [
                    'id' => (int) $row['id'],
                    // The top of a source is shown under the source's name, as in browsing.
                    'name' => (string) ($row['relative_path'] === '' ? $row['root_name'] : $row['name']),
                    'relative_path' => (string) $row['relative_path'],
                    'item_count' => $count,
                    'duration_ms' => $count > 0 && (int) $row['unknown_lengths'] === 0 && $row['duration_ms'] !== null
                        ? (int) $row['duration_ms']
                        : null,
                    'artist' => $library === 'music' && (int) $row['artists'] === 1 ? (string) $row['artist'] : null,
                    'year' => $library === 'music' && (int) $row['years'] === 1 ? (string) $row['year'] : null,
                    'first_item_id' => $row['first_item_id'] === null ? null : (int) $row['first_item_id'],
                    'pair' => (int) $row['root_id'] . ':' . $row['path_hash'],
                ];
            }
        }
        return $facts;
    }

    /** "S01E02" or "1x02" in the file's own name: a season and an episode, spelt out. */
    public static function namedEpisode(string $relativePath): bool
    {
        $parsed = EpisodeOrder::parse($relativePath);
        return $parsed !== null && $parsed['scheme'] === 'explicit' && $parsed['season'] > 0;
    }
}
