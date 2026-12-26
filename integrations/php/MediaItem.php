<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** A file as every list draws it. */
final class MediaItem
{
    /**
     * What every listing selects of a file — a folder's, a queue's, a shelf's and a playlist's alike — and what {@see
     * publicItem()} turns into the item the interface draws.
     */
    public const ITEM_COLUMNS = "mi.id, mi.relative_path, mi.media_kind, mi.mime_type, mi.file_extension,
                       (SELECT LEFT(HEX(mao.content_hash), 16) FROM media_artwork_overrides mao WHERE mao.media_item_id = mi.id) AS artwork_revision,
                       COALESCE(mo.title, mi.title) AS title,
                       COALESCE(mo.artist, mi.artist) AS artist,
                       COALESCE(mo.album, mi.album) AS album,
                       COALESCE(
                           mo.year,
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.year')),
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.year'))
                       ) AS year,
                       COALESCE(
                           mo.genre,
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.genre')),
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.genre'))
                       ) AS genre,
                       mi.duration_ms, mi.size_bytes,
                       COALESCE(
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.bitrate')),
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.bitrate'))
                       ) AS bitrate,
                       COALESCE(
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.sample_rate')),
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.sample_rate'))
                       ) AS sample_rate,
                       COALESCE(
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.channels')),
                           JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.channels'))
                       ) AS channels,
                       COALESCE(JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.gain')), mi.loudness_gain) AS gain,
                       mi.video_width, mi.video_height, mi.video_codec, mi.audio_codec, mi.is_hdr,
                       mi.metadata_json,
                       COALESCE(ur.favorite, 0) AS favorite, ur.rating,
                       COALESCE(ps.play_count, 0) AS play_count,
                       COALESCE(mpt.play_count, 0) AS total_play_count,
                       COALESCE(ra.avg_rating, 0) AS avg_rating,
                       COALESCE(ra.rating_count, 0) AS rating_count,
                       COALESCE(ra.favorite_count, 0) AS favorite_count";

    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * Full cards for a set of ids, keyed by id so callers keep their own order.
     *
     * @param array<int, int> $ids
     * @return array<int, array<string, mixed>>
     */
    public function itemsById(Identity $identity, array $ids): array
    {
        $ids = array_values(array_unique($ids));
        $placeholders = implode(', ', array_map(static fn (int $i): string => ':pick' . $i, range(0, count($ids) - 1)));
        $statement = $this->database->prepare(
            self::itemSelect('md.id AS directory_id') . "
                LEFT JOIN media_directories md
                       ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash AND md.deleted_at IS NULL
              WHERE mi.id IN ({$placeholders})"
        );
        Input::bindIdentity($statement, $identity);
        foreach ($ids as $index => $id) {
            $statement->bindValue(':pick' . $index, $id, PDO::PARAM_INT);
        }
        $statement->execute();
        $items = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $items[(int) $row['id']] = [
                'item' => self::publicItem($row),
                'directory_id' => $row['directory_id'] === null ? null : (int) $row['directory_id'],
            ];
        }
        return $items;
    }

    /**
     * @param string $extraColumns further expressions to select alongside the item,
     *                             for callers that carry a per-row fact of their own
     */
    public static function itemSelect(string $extraColumns = ''): string
    {
        $extra = $extraColumns === '' ? '' : ",\n                       " . $extraColumns;
        return 'SELECT ' . self::ITEM_COLUMNS . "{$extra}
                FROM media_items mi
                LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
                LEFT JOIN user_ratings ur ON ur.media_item_id = mi.id AND ur.user_id = :rating_user_id
                LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = :playback_user_id
                LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
                LEFT JOIN " . LibraryRules::RATINGS_SQL . " ra ON ra.media_item_id = mi.id";
    }

    /**
     * A row selected with ITEM_COLUMNS as the item the interface draws.
     *
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    public static function publicItem(array $row): array
    {
        $path = is_string($row['relative_path'] ?? null) ? $row['relative_path'] : '';
        $title = is_string($row['title'] ?? null) && trim($row['title']) !== ''
            ? trim($row['title'])
            : substr((string) strrchr('/' . $path, '/'), 1);
        return [
            'id' => (int) $row['id'],
            'relative_path' => $path,
            'media_kind' => (string) $row['media_kind'],
            'mime_type' => is_string($row['mime_type'] ?? null) ? $row['mime_type'] : null,
            'file_extension' => is_string($row['file_extension'] ?? null) ? $row['file_extension'] : null,
            'title' => $title,
            'artist' => Input::optionalString($row['artist'] ?? null),
            'album' => Input::optionalString($row['album'] ?? null),
            'year' => Input::optionalString($row['year'] ?? null),
            'genre' => Input::optionalString($row['genre'] ?? null),
            // Part of the picture's address: an address that stays is a picture the browser need not ask about again.
            'artwork_revision' => Input::optionalString($row['artwork_revision'] ?? null),
            'duration_ms' => $row['duration_ms'] === null ? null : (int) $row['duration_ms'],
            'size_bytes' => $row['size_bytes'] === null ? null : (int) $row['size_bytes'],
            'bitrate' => $row['bitrate'] === null ? null : (int) $row['bitrate'],
            'sample_rate' => $row['sample_rate'] === null ? null : (int) $row['sample_rate'],
            'channels' => $row['channels'] === null ? null : (int) $row['channels'],
            // From the file's tags, or measured (loudness.py): dB to ReplayGain's level.
            'gain' => isset($row['gain']) ? (float) $row['gain'] : null,
            'favorite' => (int) ($row['favorite'] ?? 0) === 1,
            'rating' => $row['rating'] === null ? null : (float) $row['rating'],
            'play_count' => (int) ($row['play_count'] ?? 0),
            'avg_rating' => round((float) ($row['avg_rating'] ?? 0), 1),
            'rating_count' => (int) ($row['rating_count'] ?? 0),
            'favorite_count' => (int) ($row['favorite_count'] ?? 0),
            // Filled by the ffprobe pass; null until a film has been probed.
            'video_width' => isset($row['video_width']) ? (int) $row['video_width'] : null,
            'video_height' => isset($row['video_height']) ? (int) $row['video_height'] : null,
            'video_codec' => Input::optionalString($row['video_codec'] ?? null),
            'audio_codec' => Input::optionalString($row['audio_codec'] ?? null),
            'is_hdr' => (int) ($row['is_hdr'] ?? 0) === 1,
            // Everything ffprobe found, for the "technical details" panel; the
            // columns above are the part worth querying and sorting on.
            'probe' => self::probeDetails($row['metadata_json'] ?? null),
        ];
    }

    /**
     * The ffprobe result, trimmed to what a viewer panel can show.
     *
     * @return array<string, mixed>|null
     */
    private static function probeDetails(mixed $metadataJson): ?array
    {
        if (!is_string($metadataJson) || $metadataJson === '') {
            return null;
        }
        $decoded = json_decode($metadataJson, true);
        $video = is_array($decoded) ? ($decoded['video'] ?? null) : null;
        if (!is_array($video)) {
            return null;
        }
        $details = [];
        foreach (
            ['container', 'video_codec', 'video_profile', 'video_bitrate', 'pixel_format',
             'color_space', 'color_transfer', 'frame_rate',
             'audio_codec', 'audio_channels', 'sample_rate', 'bitrate', 'hdr',
             'subtitle_languages', 'subtitle_streams', 'audio_streams',
             // Probe schema 2 and later: every selectable track, not only the first.
             'audio_tracks', 'subtitle_tracks'] as $key
        ) {
            if (array_key_exists($key, $video)) {
                $details[$key] = $video[$key];
            }
        }
        $pixelFormat = is_string($video['pixel_format'] ?? null) ? $video['pixel_format'] : '';
        if (preg_match('/(\d{1,2})(?:le|be)$/D', $pixelFormat, $matches) === 1) {
            $details['bit_depth'] = (int) $matches[1];
        } elseif ($pixelFormat !== '') {
            $details['bit_depth'] = 8;
        }
        return $details === [] ? null : $details;
    }

    /**
     * Where this account left each film of a listing, for the line on its card.
     *
     * @param array<int, array<string, mixed>> $items items as publicItem() draws them
     * @return array<int, array<string, mixed>>
     */
    public static function withSavedPositions(PDO $database, Identity $identity, array $items): array
    {
        if ($identity->isGuest) {
            return $items;
        }
        $ids = [];
        foreach ($items as $item) {
            if (($item['media_kind'] ?? '') === 'video' && (int) ($item['duration_ms'] ?? 0) > 0) {
                $ids[] = (int) $item['id'];
            }
        }
        if ($ids === []) {
            return $items;
        }
        $statement = $database->prepare(
            'SELECT media_item_id, last_position_ms FROM playback_stats
              WHERE user_id = ? AND media_item_id IN (' . implode(',', array_fill(0, count($ids), '?')) . ')
                AND last_position_ms > 0'
        );
        $statement->execute([$identity->userId, ...$ids]);
        $positions = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $positions[(int) $row['media_item_id']] = (int) $row['last_position_ms'];
        }
        foreach ($items as $index => $item) {
            $position = $positions[(int) ($item['id'] ?? 0)] ?? 0;
            $duration = (int) ($item['duration_ms'] ?? 0);
            if ($position <= 0 || $duration <= 0
                || $position < $duration * LibraryRules::BEGUN || $position > $duration * LibraryRules::SEEN) {
                continue;
            }
            $items[$index]['position_ms'] = $position;
            $items[$index]['progress'] = round($position / $duration, 3);
        }
        return $items;
    }
}
