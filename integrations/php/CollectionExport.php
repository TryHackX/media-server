<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Playlists and ratings as files to take elsewhere. */
final class CollectionExport
{
    private readonly Access $access;
    private readonly AppSettings $settings;
    private readonly AuditLog $trail;
    private readonly Collections $collections;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
        $this->settings = new AppSettings($database);
        $this->trail = new AuditLog($database);
        $this->collections = new Collections($database);
    }

    /** This installation's own mark: an item's number in a file means something only where the file was made. */
    public function installation(): string
    {
        $mark = $this->settings->storedSetting('installation_id', '');
        if ($mark !== '') {
            return $mark;
        }
        // It begins with a letter, so no spreadsheet takes it for a number.
        $this->database->prepare("INSERT IGNORE INTO app_settings (setting_key, setting_value) VALUES ('installation_id', :mark)")
            ->execute(['mark' => 'ms-' . bin2hex(random_bytes(16))]);
        return $this->settings->storedSetting('installation_id', '');
    }

    /**
     * One playlist as a file, carrying identifiers rather than paths.
     *
     * @return array{filename:string,mime_type:string,body:string,count:int}
     */
    public function exportCollection(Identity $identity, int $collectionId, string $format): array
    {
        $format = Input::enumValue($format, ['m3u', 'xspf']);
        $collection = $this->collections->accessibleCollection($identity, $collectionId);
        $this->access->assertLibraryAccess($identity, (string) $collection['media_kind']);

        // One statement for the whole list, in the order the list is read in, through the same scope the interface
        // reads it with — so a smart list still exports exactly what it shows.
        $rows = $this->collections->collectionEntries($identity, $collection, PlaylistParser::MAX_ENTRIES);
        $name = self::exportFileName((string) $collection['name'], $format);
        $body = $format === 'xspf'
            ? self::renderXspf((string) $collection['name'], $rows, $this->installation())
            : self::renderM3u($rows, $this->installation());
        $this->trail->audit($identity->userId, 'collection.export', 'user_collection', (string) $collectionId, [
            'format' => $format,
            'entries' => count($rows),
        ]);
        return [
            'filename' => $name,
            'mime_type' => $format === 'xspf' ? 'application/xspf+xml' : 'audio/x-mpegurl',
            'body' => $body,
            'count' => count($rows),
        ];
    }

    /**
     * This account's ratings and favourites as CSV.
     *
     * @return array{filename:string,mime_type:string,body:string,count:int}
     */
    public function exportRatings(Identity $identity, string $format = 'csv', string $separator = 'comma'): array
    {
        $format = Input::enumValue($format, ['csv', 'json']);
        $semicolon = Input::enumValue($separator, ['comma', 'semicolon']) === 'semicolon';
        // Only libraries the account can still open: a group that has lost the
        // films keeps its film ratings, but they are not read back out as titles.
        $reachable = $this->access->accessibleRootSql($identity);
        $statement = $this->database->prepare(
            "SELECT ur.media_item_id, ur.rating, ur.favorite, mi.content_fingerprint,
                    COALESCE(mo.title, mi.title, '') AS title,
                    COALESCE(mo.artist, mi.artist, '') AS artist,
                    mi.media_kind
             FROM user_ratings ur
             INNER JOIN media_items mi ON mi.id = ur.media_item_id AND mi.deleted_at IS NULL
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE ur.user_id = :user_id AND (ur.rating IS NOT NULL OR ur.favorite = 1) AND {$reachable}
             ORDER BY ur.media_item_id
             LIMIT " . PlaylistParser::MAX_ENTRIES
        );
        $statement->execute(['user_id' => $identity->userId]);
        $rows = $statement->fetchAll(PDO::FETCH_ASSOC);

        $this->trail->audit($identity->userId, 'ratings.export', 'user', (string) $identity->userId, [
            'entries' => count($rows),
            'format' => $format,
        ]);

        if ($format === 'json') {
            // JSON keeps the types the data actually has — a rating is a number and a favourite is a boolean — where
            // CSV flattens everything to text and leaves the reader to guess.
            $entries = array_map(
                static fn (array $row): array => [
                    'media_item_id' => (int) $row['media_item_id'],
                    // Identifies the file itself, so this row still means
                    // something in an installation that never saw our ids.
                    'fingerprint' => $row['content_fingerprint'] === null ? null : (string) $row['content_fingerprint'],
                    'media_kind' => (string) $row['media_kind'],
                    'title' => (string) $row['title'],
                    'artist' => ((string) $row['artist']) === '' ? null : (string) $row['artist'],
                    'rating' => $row['rating'] === null ? null : (float) $row['rating'],
                    'favorite' => (int) $row['favorite'] === 1,
                ],
                $rows
            );
            $document = [
                // Named and versioned, so an importer can tell this file apart
                // from any other JSON somebody drops on it.
                'format' => 'tryhackx-media-ratings',
                'version' => 1,
                'source' => $this->installation(),
                'exported_at' => gmdate('c'),
                'count' => count($entries),
                'entries' => $entries,
            ];
            return [
                'filename' => 'oceny-' . date('Y-m-d') . '.json',
                'mime_type' => 'application/json; charset=utf-8',
                'body' => json_encode($document, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT) . "\n",
                'count' => count($entries),
            ];
        }

        $mark = $this->installation();
        $line = static fn (array $fields): string => implode($semicolon ? ';' : ',', array_map(self::csvField(...), $fields));
        $lines = [$line(['media_item_id', 'fingerprint', 'media_kind', 'title', 'artist', 'rating', 'favorite', 'source'])];
        foreach ($rows as $row) {
            $lines[] = $line([
                (string) $row['media_item_id'],
                (string) ($row['content_fingerprint'] ?? ''),
                (string) $row['media_kind'],
                (string) $row['title'],
                (string) $row['artist'],
                $row['rating'] === null ? '' : number_format((float) $row['rating'], 1, $semicolon ? ',' : '.', ''),
                (int) $row['favorite'] === 1 ? '1' : '0',
                $mark,
            ]);
        }
        return [
            'filename' => 'oceny-' . date('Y-m-d') . '.csv',
            'mime_type' => 'text/csv; charset=utf-8',
            // A BOM, because this file is opened in Excel more often than not and
            // without one every Polish character in it arrives broken.
            'body' => "\xEF\xBB\xBF" . implode("\r\n", $lines) . "\r\n",
            'count' => count($rows),
        ];
    }

    /** @param array<int, array<string, mixed>> $rows */
    private static function renderM3u(array $rows, string $source): string
    {
        $lines = ['#EXTM3U', '#TRYHACKX-SOURCE:' . $source];
        foreach ($rows as $row) {
            $seconds = (int) round(((int) ($row['duration_ms'] ?? 0)) / 1000);
            $label = trim((string) ($row['artist'] ?? '')) !== ''
                ? $row['artist'] . ' - ' . $row['title']
                : (string) $row['title'];
            // Newlines in a title would forge extra entries; nothing else in an
            // EXTINF line can hurt a parser.
            $lines[] = '#EXTINF:' . ($seconds > 0 ? $seconds : -1) . ',' . str_replace(["\r", "\n"], ' ', $label);
            // A comment, so every M3U reader ignores it and ours can use it to
            // find the same file in a library that has never seen our ids.
            if ($row['fingerprint'] !== null) {
                $lines[] = '#TRYHACKX-FINGERPRINT:' . $row['fingerprint'];
            }
            $lines[] = PlaylistParser::ITEM_PREFIX . (int) $row['id'];
        }
        return implode("\n", $lines) . "\n";
    }

    /** @param array<int, array<string, mixed>> $rows */
    private static function renderXspf(string $title, array $rows, string $source): string
    {
        // Some characters may not stand in XML in any form, and one of them in one title made the whole file unreadable.
        $escape = static fn (string $value): string => htmlspecialchars(
            (string) preg_replace('/[^\x{9}\x{A}\x{D}\x{20}-\x{D7FF}\x{E000}-\x{FFFD}\x{10000}-\x{10FFFF}]/u', ' ', $value), ENT_XML1 | ENT_QUOTES, 'UTF-8');
        $parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<playlist version="1" xmlns="http://xspf.org/ns/0/">',
            '  <title>' . $escape($title) . '</title>',
            '  <meta rel="urn:tryhackx:source">' . $source . '</meta>',
            '  <trackList>',
        ];
        foreach ($rows as $row) {
            $parts[] = '    <track>';
            // <identifier> is exactly what XSPF has for "the sender's own id"; <location> is deliberately absent,
            // because that is the field that would carry a path.
            $parts[] = '      <identifier>' . PlaylistParser::ITEM_PREFIX . (int) $row['id'] . '</identifier>';
            // <meta> is XSPF's own slot for "something the sender knows"; it is
            // the fingerprint that makes this file mean anything elsewhere.
            if ($row['fingerprint'] !== null) {
                $parts[] = '      <meta rel="urn:tryhackx:fingerprint">' . $row['fingerprint'] . '</meta>';
            }
            $parts[] = '      <title>' . $escape((string) $row['title']) . '</title>';
            if (trim((string) ($row['artist'] ?? '')) !== '') {
                $parts[] = '      <creator>' . $escape((string) $row['artist']) . '</creator>';
            }
            if ((int) ($row['duration_ms'] ?? 0) > 0) {
                $parts[] = '      <duration>' . (int) $row['duration_ms'] . '</duration>';
            }
            $parts[] = '    </track>';
        }
        $parts[] = '  </trackList>';
        $parts[] = '</playlist>';
        return implode("\n", $parts) . "\n";
    }

    /** A CSV field, quoted the way every spreadsheet expects. */
    private static function csvField(string $value): string
    {
        $clean = str_replace(["\r", "\n"], ' ', $value);
        if ($clean !== '' && strpbrk($clean[0], "=+-@\t") !== false) {
            $clean = "'" . $clean;
        }
        return '"' . str_replace('"', '""', $clean) . '"';
    }

    /** A download name that survives every filesystem and reveals no path. */
    private static function exportFileName(string $collectionName, string $format): string
    {
        $safe = preg_replace('/[^\p{L}\p{N} _-]+/u', '', $collectionName) ?? '';
        $safe = trim((string) preg_replace('/\s+/u', ' ', $safe));
        if ($safe === '') {
            $safe = 'playlista';
        }
        return mb_substr($safe, 0, 60) . '.' . $format;
    }
}
