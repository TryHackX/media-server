<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** The filters of a library: which are worth offering, and what each lets through. */
final class LibraryFilters
{
    /** What a library view can be narrowed by, as its address and a remembered queue name it. */
    public const FILTERS = [
        'resolution', 'hdr', 'video_codec', 'audio_codec', 'genre', 'tag_genre', 'decade', 'format', 'quality', 'hires',
    ];
    /** The longest genre a filter takes: what is longer is somebody's list of genres, not one. */
    private const GENRE_LIMIT = 191;
    /**
     * Picture filters, from what ffprobe wrote into the catalogue.
     *
     * @var array<string, array{0:int,1:int}> class -> the least longer side, the least shorter side
     */
    private const PICTURE_CLASSES = ['uhd' => [3400, 1800], 'fhd' => [1800, 1000], 'hd' => [1200, 700]];
    /** Containers that keep every sample. */
    public const LOSSLESS_EXTENSIONS = ['flac', 'wav', 'aif', 'aiff', 'alac', 'ape', 'wv'];
    /** Where "high bitrate" starts for a lossy file, in bits per second. */
    private const HIGH_BITRATE = 320000;
    /** Sample rate above CD and studio-standard 48 kHz, i.e. an actual hi-res master. */
    private const HIRES_SAMPLE_RATE = 88200;

    private readonly BridgeCache $cache;

    public function __construct(private readonly PDO $database)
    {
        $this->cache = new BridgeCache($database);
    }

    /**
     * Which picture filters are worth offering for this library.
     *
     * @return array<string, mixed>
     */
    public function filterOptions(string $kind): array
    {
        LibraryFolders::assertKind($kind);
        // The same for every account, a pass over the whole library to work out (three for music, each digging tags
        // out of JSON), and asked for on every visit to a library page: remembered until the next scan, or five
        // minutes, so tags the reader fills in after a scan show up soon.
        return $this->cache->remembered(
            "filters:v1:{$kind}",
            300,
            fn (): array => $kind === 'music' ? $this->audioFilterOptions($kind) : $this->videoFilterOptions($kind)
        );
    }

    /**
     * The film library's filters, counted by the database.
     *
     * @return array<string, mixed>
     */
    private function videoFilterOptions(string $kind): array
    {
        $scope = "FROM media_items mi
                  INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                 WHERE " . LibraryRules::filesSql($kind) . "
                   AND mi.deleted_at IS NULL
                   AND mi.catalog_status = 'ready'
                   AND mi.video_height IS NOT NULL";
        // Each film is counted in the highest class it reaches.
        $bands = [];
        $higher = null;
        foreach (array_keys(self::PICTURE_CLASSES) as $label) {
            $reaches = self::pictureSql($label);
            $bands[] = 'SUM(' . $reaches . ($higher === null ? '' : " AND NOT {$higher}") . ") AS band_{$label}";
            $higher = $reaches;
        }
        $totals = $this->database->prepare(
            'SELECT COUNT(*) AS probed, SUM(mi.is_hdr = 1) AS hdr, ' . implode(', ', $bands) . ' ' . $scope
        );
        $totals->execute();
        $row = $totals->fetch(PDO::FETCH_ASSOC) ?: [];
        $resolutions = [];
        foreach (array_keys(self::PICTURE_CLASSES) as $label) {
            if ((int) ($row["band_{$label}"] ?? 0) > 0) {
                $resolutions[$label] = (int) $row["band_{$label}"];
            }
        }
        $codecs = function (string $column) use ($scope, $kind): array {
            $statement = $this->database->prepare(
                "SELECT mi.{$column} AS codec, COUNT(*) AS films {$scope}
                    AND mi.{$column} IS NOT NULL AND mi.{$column} <> ''
                  GROUP BY mi.{$column}
                  ORDER BY films DESC, codec ASC"
            );
            $statement->execute();
            return array_map(
                static fn (array $codec): array => ['value' => (string) $codec['codec'], 'count' => (int) $codec['films']],
                $statement->fetchAll(PDO::FETCH_ASSOC)
            );
        };
        return [
            'probed' => (int) ($row['probed'] ?? 0),
            'video_codecs' => $codecs('video_codec'),
            'audio_codecs' => $codecs('audio_codec'),
            'resolutions' => $resolutions,
            'hdr' => (int) ($row['hdr'] ?? 0),
            'genres' => $this->genreOptions($kind),
            'decades' => $this->decadeOptions($kind),
            'unidentified' => $this->unidentifiedCount($kind),
            // Absent for films; kept so both libraries answer with one shape.
            'formats' => [],
            'tag_genres' => [],
            'quality' => ['lossless' => 0, 'high' => 0, 'standard' => 0],
        ];
    }

    /**
     * Genres present in this library, with how many films carry each.
     *
     * @return list<array{id:int,slug:string,name_pl:string,name_en:string,count:int}>
     */
    private function genreOptions(string $kind): array
    {
        // Counted per genre id and named afterwards.
        $statement = $this->database->prepare(
            "SELECT mg.id, mg.slug, mg.name_pl, mg.name_en, counted.films
             FROM (
               SELECT mig.genre_id, COUNT(*) AS films
               FROM media_item_genres mig
               INNER JOIN media_items mi ON mi.id = mig.media_item_id
               INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               WHERE " . LibraryRules::filesSql($kind) . "
                 AND mi.deleted_at IS NULL
                 AND mi.catalog_status = 'ready'
               GROUP BY mig.genre_id
             ) counted
             INNER JOIN media_genres mg ON mg.id = counted.genre_id
             ORDER BY counted.films DESC, mg.name_pl ASC"
        );
        $statement->execute();
        return array_map(
            static fn (array $row): array => [
                'id' => (int) $row['id'],
                'slug' => (string) $row['slug'],
                'name_pl' => (string) $row['name_pl'],
                'name_en' => (string) $row['name_en'],
                'count' => (int) $row['films'],
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /** How many files carry no genre at all. */
    private function unidentifiedCount(string $kind): int
    {
        $missing = $kind === 'movies'
            ? 'NOT EXISTS (SELECT 1 FROM media_item_genres mig WHERE mig.media_item_id = mi.id)'
            : '(' . self::audioText('genre') . " IS NULL OR " . self::audioText('genre') . " = '')";
        $statement = $this->database->prepare(
            "SELECT COUNT(*)
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE " . LibraryRules::filesSql($kind) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND {$missing}"
        );
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /**
     * Genres the music library carries, read from the tags themselves.
     *
     * @return list<array{value:string,count:int}>
     */
    private function tagGenreOptions(string $kind): array
    {
        $tag = self::audioText('genre');
        $statement = $this->database->prepare(
            "SELECT {$tag} AS genre, COUNT(*) AS tracks
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE " . LibraryRules::filesSql($kind) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND {$tag} IS NOT NULL AND {$tag} <> '' AND CHAR_LENGTH({$tag}) <= " . self::GENRE_LIMIT . "
             GROUP BY genre
             HAVING tracks >= 3
             ORDER BY tracks DESC, genre ASC
             LIMIT 60"
        );
        $statement->execute();
        return array_map(
            static fn (array $row): array => ['value' => (string) $row['genre'], 'count' => (int) $row['tracks']],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * Decades the library covers, with a count each.
     *
     * @return list<array{decade:int,count:int}>
     */
    private function decadeOptions(string $kind): array
    {
        $statement = $this->database->prepare(
            "SELECT FLOOR(mi.release_year / 10) * 10 AS decade, COUNT(*) AS films
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE " . LibraryRules::filesSql($kind) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND mi.release_year IS NOT NULL
             GROUP BY decade
             ORDER BY decade DESC"
        );
        $statement->execute();
        return array_map(
            static fn (array $row): array => ['decade' => (int) $row['decade'], 'count' => (int) $row['films']],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * What is worth offering in the music library, counted from the catalogue.
     *
     * @return array<string, mixed>
     */
    private function audioFilterOptions(string $kind): array
    {
        $lossless = self::losslessCondition();
        $bitrate = self::audioTag('bitrate');
        $rate = self::audioTag('sample_rate');
        $statement = $this->database->prepare(
            "SELECT LOWER(mi.file_extension) AS format, COUNT(*) AS files,
                    SUM({$lossless}) AS lossless,
                    SUM(NOT {$lossless} AND {$bitrate} >= " . self::HIGH_BITRATE . ") AS high,
                    SUM({$rate} >= " . self::HIRES_SAMPLE_RATE . ") AS hires
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE " . LibraryRules::filesSql('music') . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND mi.file_extension IS NOT NULL
             GROUP BY LOWER(mi.file_extension)
             ORDER BY files DESC"
        );
        $statement->execute();
        $formats = [];
        $total = 0;
        $losslessCount = 0;
        $highCount = 0;
        $hiresCount = 0;
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $formats[] = ['value' => (string) $row['format'], 'count' => (int) $row['files']];
            $total += (int) $row['files'];
            $losslessCount += (int) $row['lossless'];
            $highCount += (int) $row['high'];
            $hiresCount += (int) $row['hires'];
        }
        return [
            'probed' => $total,
            'formats' => $formats,
            'quality' => [
                'lossless' => $losslessCount,
                'high' => $highCount,
                'standard' => max(0, $total - $losslessCount - $highCount),
            ],
            'hires' => $hiresCount,
            // Genre was left out of this library until the tags were actually read: a single track in 12,807 carried
            // one, which made the select a dead end.
            'tag_genres' => $this->tagGenreOptions($kind),
            'decades' => $this->decadeOptions($kind),
            'unidentified' => $this->unidentifiedCount($kind),
            // Absent for music, but the shape has to match what the film library
            // sends or the client would need two response types.
            'video_codecs' => [],
            'audio_codecs' => [],
            'resolutions' => [],
            'genres' => [],
        ];
    }

    /**
     * @param array<string, mixed> $raw
     * @return array<string, string|int> only the filters that were actually set
     */
    public static function normalizeFilters(array $raw): array
    {
        $filters = [];
        $resolution = $raw['resolution'] ?? '';
        if (is_string($resolution) && $resolution !== '' && $resolution !== 'any') {
            if (!array_key_exists($resolution, self::PICTURE_CLASSES)) {
                throw new BridgeRequestException();
            }
            $filters['resolution'] = $resolution;
        }
        $hdr = $raw['hdr'] ?? '';
        if (is_string($hdr) && $hdr !== '' && $hdr !== 'any') {
            if (!in_array($hdr, ['yes', 'no'], true)) {
                throw new BridgeRequestException();
            }
            $filters['hdr'] = $hdr;
        }
        foreach (['video_codec', 'audio_codec'] as $key) {
            $codec = $raw[$key] ?? '';
            if (is_string($codec) && $codec !== '' && $codec !== 'any') {
                if (preg_match('/^[a-z0-9_.-]{1,32}$/D', $codec) !== 1) {
                    throw new BridgeRequestException();
                }
                $filters[$key] = $codec;
            }
        }
        // What a film is about rather than what it is made of.
        $genre = $raw['genre'] ?? '';
        if (is_string($genre) && $genre !== '' && $genre !== 'any') {
            if (preg_match('/^[a-z0-9-]{1,48}$/D', $genre) !== 1) {
                throw new BridgeRequestException();
            }
            $filters['genre'] = $genre;
        }
        $tagGenre = $raw['tag_genre'] ?? '';
        if (is_string($tagGenre) && $tagGenre !== '' && $tagGenre !== 'any') {
            if (mb_strlen($tagGenre) > self::GENRE_LIMIT) {
                throw new BridgeRequestException();
            }
            $filters['tag_genre'] = $tagGenre;
        }
        $decade = $raw['decade'] ?? '';
        if (is_string($decade) && $decade !== '' && $decade !== 'any') {
            if (preg_match('/^(1[89]|20)\d0$/D', $decade) !== 1) {
                throw new BridgeRequestException();
            }
            $filters['decade'] = (int) $decade;
        }
        // Music filters. The audio side has no probe columns, so these read the
        // tags Mutagen stored; the file's own extension answers "lossless?".
        $format = $raw['format'] ?? '';
        if (is_string($format) && $format !== '' && $format !== 'any') {
            if (preg_match('/^[a-z0-9]{1,8}$/D', $format) !== 1) {
                throw new BridgeRequestException();
            }
            $filters['format'] = $format;
        }
        $quality = $raw['quality'] ?? '';
        if (is_string($quality) && $quality !== '' && $quality !== 'any') {
            if (!in_array($quality, ['lossless', 'high', 'standard'], true)) {
                throw new BridgeRequestException();
            }
            $filters['quality'] = $quality;
        }
        $hires = $raw['hires'] ?? '';
        if (is_string($hires) && $hires !== '' && $hires !== 'any') {
            if (!in_array($hires, ['yes', 'no'], true)) {
                throw new BridgeRequestException();
            }
            $filters['hires'] = $hires;
        }
        return $filters;
    }

    /** Whether a film's picture reaches a class. One whose size is not known reaches none. */
    private static function pictureSql(string $class): string
    {
        [$longer, $shorter] = self::PICTURE_CLASSES[$class];
        return "(GREATEST(mi.video_width, mi.video_height) >= {$longer} OR LEAST(mi.video_width, mi.video_height) >= {$shorter})";
    }

    /** SQL for a numeric audio tag Mutagen wrote into metadata_json. */
    private static function audioTag(string $name): string
    {
        return "CAST(JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.{$name}')) AS UNSIGNED)";
    }

    /** SQL for a textual audio tag (genre and friends), as written by the tagger. */
    private static function audioText(string $name): string
    {
        return "JSON_UNQUOTE(JSON_EXTRACT(mi.metadata_json, '$.audio.{$name}'))";
    }

    private static function losslessCondition(): string
    {
        $quoted = implode(', ', array_map(static fn (string $ext): string => "'{$ext}'", self::LOSSLESS_EXTENSIONS));
        return "LOWER(mi.file_extension) IN ({$quoted})";
    }

    /**
     * @param array<string, string|int> $filters
     * @return array<int, string> SQL conditions; parameters are bound by bindFilters
     */
    public static function filterConditions(array $filters): array
    {
        $conditions = [];
        if (isset($filters['resolution'])) {
            $conditions[] = self::pictureSql((string) $filters['resolution']);
        }
        if (isset($filters['hdr'])) {
            // The column says 0 of a poster and of a film nobody has read yet as well.
            $conditions[] = $filters['hdr'] === 'yes'
                ? 'mi.is_hdr = 1'
                : "mi.media_kind = 'video' AND mi.video_height IS NOT NULL AND mi.is_hdr = 0";
        }
        if (isset($filters['video_codec'])) {
            $conditions[] = 'mi.video_codec = :filter_video_codec';
        }
        if (isset($filters['audio_codec'])) {
            $conditions[] = 'mi.audio_codec = :filter_audio_codec';
        }
        if (isset($filters['genre'])) {
            $carries = 'EXISTS (SELECT 1 FROM media_item_genres mig'
                . ' INNER JOIN media_genres mg ON mg.id = mig.genre_id'
                . ' WHERE mig.media_item_id = mi.id AND mg.slug = :filter_genre)';
            $conditions[] = $filters['genre'] === 'none'
                ? "mi.media_kind = 'video' AND NOT EXISTS (SELECT 1 FROM media_item_genres mig"
                    . ' WHERE mig.media_item_id = mi.id)'
                : $carries;
        }
        if (isset($filters['tag_genre'])) {
            $tag = self::audioText('genre');
            $conditions[] = $filters['tag_genre'] === 'none'
                ? "mi.media_kind = 'audio' AND ({$tag} IS NULL OR {$tag} = '')"
                : "{$tag} = :filter_tag_genre";
        }
        if (isset($filters['decade'])) {
            $conditions[] = 'mi.release_year BETWEEN :filter_decade_from AND :filter_decade_to';
        }
        // A music folder also holds covers and .nfo files.
        if (isset($filters['format']) || isset($filters['quality']) || isset($filters['hires'])) {
            $conditions[] = "mi.media_kind = 'audio'";
        }
        if (isset($filters['format'])) {
            $conditions[] = 'LOWER(mi.file_extension) = :filter_format';
        }
        if (isset($filters['quality'])) {
            $lossless = self::losslessCondition();
            $bitrate = self::audioTag('bitrate');
            $conditions[] = match ($filters['quality']) {
                'lossless' => $lossless,
                // A lossy file at 320 kb/s and up; lossless has its own answer above.
                'high' => "NOT {$lossless} AND {$bitrate} >= " . self::HIGH_BITRATE,
                default => "NOT {$lossless} AND ({$bitrate} IS NULL OR {$bitrate} < " . self::HIGH_BITRATE . ')',
            };
        }
        if (isset($filters['hires'])) {
            $rate = self::audioTag('sample_rate');
            $conditions[] = $filters['hires'] === 'yes'
                ? "{$rate} >= " . self::HIRES_SAMPLE_RATE
                : "({$rate} IS NULL OR {$rate} < " . self::HIRES_SAMPLE_RATE . ')';
        }
        return $conditions;
    }

    /** @param array<string, string|int> $filters */
    public static function bindFilters(PDOStatement $statement, array $filters): void
    {
        if (isset($filters['video_codec'])) {
            $statement->bindValue(':filter_video_codec', $filters['video_codec'], PDO::PARAM_STR);
        }
        if (isset($filters['audio_codec'])) {
            $statement->bindValue(':filter_audio_codec', $filters['audio_codec'], PDO::PARAM_STR);
        }
        if (isset($filters['format'])) {
            $statement->bindValue(':filter_format', $filters['format'], PDO::PARAM_STR);
        }
        if (isset($filters['genre']) && $filters['genre'] !== 'none') {
            $statement->bindValue(':filter_genre', $filters['genre'], PDO::PARAM_STR);
        }
        if (isset($filters['tag_genre']) && $filters['tag_genre'] !== 'none') {
            $statement->bindValue(':filter_tag_genre', $filters['tag_genre'], PDO::PARAM_STR);
        }
        if (isset($filters['decade'])) {
            $decade = (int) $filters['decade'];
            $statement->bindValue(':filter_decade_from', $decade, PDO::PARAM_INT);
            $statement->bindValue(':filter_decade_to', $decade + 9, PDO::PARAM_INT);
        }
    }
}
