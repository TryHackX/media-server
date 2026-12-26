<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/**
 * Reading an uploaded playlist or ratings file into plain entries.
 *
 * Nothing here touches the database or decides what an entry means — it only
 * turns bytes into a list of "this is what the file said", so that the matching
 * that follows has one shape to work with whether the upload was an M3U, an
 * XSPF or a spreadsheet.
 *
 * Every format is bounded twice, by bytes and by entries. A playlist is a file
 * somebody hands the server, and both a hundred-megabyte upload and a
 * million-line one are ways to make it hurt.
 */
final class PlaylistParser
{
    /** Largest upload accepted, before any of it is parsed. */
    public const MAX_BYTES = 20 * 1024 * 1024;

    /** Most entries written into one file, and read out of one; the rest is reported, never silently cut. */
    public const MAX_ENTRIES = 50000;

    /** Our own export writes this in front of an item id. */
    public const ITEM_PREFIX = 'tryhackx:item:';

    /**
     * Entries from whatever this file turns out to be.
     *
     * The format is decided by looking at the content rather than at the file
     * name, because a name is whatever the person renamed it to.
     *
     * @return array{kind:string,entries:list<array<string,mixed>>,truncated:bool}
     */
    public static function parse(string $body): array
    {
        if ($body === '') {
            throw new BridgeRequestException('Plik jest pusty.');
        }
        if (strlen($body) > self::MAX_BYTES) {
            throw new BridgeRequestException('Plik jest zbyt duży (limit 20 MB).');
        }
        // A UTF-8 BOM is what our own CSV export writes for Excel's sake, and
        // left in place it becomes part of the first column's name.
        $body = str_starts_with($body, "\xEF\xBB\xBF") ? substr($body, 3) : $body;
        if (!mb_check_encoding($body, 'UTF-8')) {
            // Windows playlists are routinely CP-1250 around here.
            $body = self::fromWindows1250($body);
        }

        $head = ltrim(substr($body, 0, 400));
        if (str_starts_with($head, '<?xml') || stripos($head, '<playlist') !== false) {
            return self::parseXspf($body);
        }
        if (str_starts_with($head, '{')) {
            return self::parseJsonRatings($body);
        }
        $separator = self::csvSeparator($head);
        return $separator === null ? self::parseM3u($body) : self::parseCsvRatings($body, $separator);
    }

    /**
     * CP-1250 to UTF-8, without mbstring.
     *
     * mbstring does not know this code page at all: asking it threw a ValueError,
     * which `@` does not silence, so exactly the playlist this branch was written
     * for — saved by Windows, with a Polish name in it — answered 500. iconv and
     * intl both know it; ISO-8859-2, which mbstring does know, is the last resort:
     * right for every Polish letter except ą, ś and ź, and still better than
     * refusing the file.
     */
    private static function fromWindows1250(string $bytes): string
    {
        if (function_exists('iconv')) {
            $converted = @iconv('CP1250', 'UTF-8//IGNORE', $bytes);
            if (is_string($converted) && $converted !== '') {
                return $converted;
            }
        }
        if (class_exists(\UConverter::class)) {
            $converted = \UConverter::transcode($bytes, 'UTF-8', 'windows-1250');
            if (is_string($converted) && $converted !== '') {
                return $converted;
            }
        }
        $converted = mb_convert_encoding($bytes, 'UTF-8', 'ISO-8859-2');
        if (is_string($converted) && $converted !== '') {
            return $converted;
        }
        throw new BridgeRequestException('Nie udało się odczytać kodowania pliku.');
    }

    /** What stands between the columns of a ratings file, or null when its first line names none of them: a spreadsheet saves with the separator of its own country. */
    private static function csvSeparator(string $head): ?string
    {
        foreach ([';', ',', "\t"] as $separator) {
            $columns = self::csvColumns(str_getcsv((string) strtok($head, "\r\n"), $separator, '"', ''));
            if (count($columns) > 1 && (isset($columns['media_item_id']) || isset($columns['rating']))) {
                return $separator;
            }
        }
        return null;
    }

    /**
     * @param array<int, string|null> $header
     * @return array<string, int> which column carries which name
     */
    private static function csvColumns(array $header): array
    {
        return array_flip(array_map(static fn (?string $name): string => strtolower(trim((string) $name)), $header));
    }

    /**
     * M3U, ours or anybody else's.
     *
     * Ours writes `tryhackx:item:9` with a `#TRYHACKX-FINGERPRINT:` comment above
     * it; theirs writes a path. Both are read the same way — a comment carries
     * context for the line that follows, and a non-comment line is an entry.
     *
     * @return array{kind:string,entries:list<array<string,mixed>>,truncated:bool}
     */
    private static function parseM3u(string $body): array
    {
        $entries = [];
        $label = '';
        $fingerprint = null;
        $source = null;
        $truncated = false;
        for ($at = 0, $length = strlen($body); $at < $length; $at = $end + 1) {
            $end = $at + strcspn($body, "\r\n", $at);
            $line = trim(substr($body, $at, $end - $at));
            if ($line === '') {
                continue;
            }
            if (str_starts_with($line, '#')) {
                if (stripos($line, '#EXTINF:') === 0) {
                    $comma = strpos($line, ',');
                    $label = $comma === false ? '' : trim(substr($line, $comma + 1));
                } elseif (stripos($line, '#TRYHACKX-FINGERPRINT:') === 0) {
                    $fingerprint = self::cleanFingerprint(substr($line, strlen('#TRYHACKX-FINGERPRINT:')));
                } elseif (stripos($line, '#TRYHACKX-SOURCE:') === 0) {
                    $source = trim(substr($line, strlen('#TRYHACKX-SOURCE:')));
                }
                continue;
            }
            if (count($entries) >= self::MAX_ENTRIES) {
                $truncated = true;
                break;
            }
            $entries[] = self::entry($line, $label, $fingerprint, $source);
            $label = '';
            $fingerprint = null;
        }
        return ['kind' => 'playlist', 'entries' => $entries, 'truncated' => $truncated];
    }

    /**
     * XSPF, parsed as XML.
     *
     * With entity loading off, and not with a regex. An uploaded XML file that
     * the server parses is the textbook place for an external entity to read
     * something off disk, and "it is only a playlist" is exactly what that
     * attack counts on.
     *
     * @return array{kind:string,entries:list<array<string,mixed>>,truncated:bool}
     */
    private static function parseXspf(string $body): array
    {
        $previous = libxml_use_internal_errors(true);
        try {
            // LIBXML_NONET refuses every network fetch. Note what is *not* here:
            // LIBXML_NOENT (which would substitute entities, the actual XXE foot-gun)
            // and LIBXML_DTDLOAD. Both are off by default and must stay off.
            $reader = \XMLReader::XML($body, null, LIBXML_NONET);
            $entries = [];
            $truncated = false;
            $source = null;
            while ($reader->read()) {
                // A playlist has no use for a document type, and that is where entities would be declared.
                if ($reader->nodeType === \XMLReader::DOC_TYPE) {
                    throw new BridgeRequestException('Nie udało się odczytać pliku XSPF.');
                }
                if ($reader->nodeType !== \XMLReader::ELEMENT) {
                    continue;
                }
                if ($reader->localName === 'meta' && $reader->getAttribute('rel') === 'urn:tryhackx:source') {
                    $source = trim($reader->readString());
                }
                if ($reader->localName !== 'track') {
                    continue;
                }
                if (count($entries) >= self::MAX_ENTRIES) {
                    $truncated = true;
                    break;
                }
                $entry = self::xspfTrack($reader->expand(), $source);
                if ($entry !== null) {
                    $entries[] = $entry;
                }
                $reader->next();
            }
            if (!$truncated && libxml_get_last_error() !== false) {
                throw new BridgeRequestException('Nie udało się odczytać pliku XSPF.');
            }
        } finally {
            libxml_clear_errors();
            libxml_use_internal_errors($previous);
        }
        return ['kind' => 'playlist', 'entries' => $entries, 'truncated' => $truncated];
    }

    /** @return array<string, mixed>|null null for a track that says nothing */
    private static function xspfTrack(\DOMNode|false $track, ?string $source): ?array
    {
        $said = ['identifier' => '', 'location' => '', 'title' => '', 'creator' => ''];
        $fingerprint = null;
        foreach ($track === false ? [] : $track->childNodes as $node) {
            $value = trim($node->textContent);
            if ($node->localName === 'meta' && $node->attributes?->getNamedItem('rel')?->nodeValue === 'urn:tryhackx:fingerprint') {
                $fingerprint = self::cleanFingerprint($value);
            } elseif (($said[$node->localName ?? ''] ?? null) === '') {
                $said[$node->localName] = $value;
            }
        }
        // An identifier may be any address a program made up for the recording; the file is what `location` names.
        $reference = stripos($said['identifier'], self::ITEM_PREFIX) === 0 || $said['location'] === '' ? $said['identifier'] : $said['location'];
        $title = trim($said['creator'] . ' - ' . $said['title'], ' -');
        return $reference === '' && $title === '' && $fingerprint === null ? null : self::entry($reference, $title, $fingerprint, $source);
    }

    /**
     * The ratings CSV, read by header name rather than by column position.
     *
     * Somebody else's export will not put the columns in our order, and reading
     * the fourth field because ours happens to be the artist there is how an
     * import writes a rating of "Depeche Mode".
     *
     * @return array{kind:string,entries:list<array<string,mixed>>,truncated:bool}
     */
    private static function parseCsvRatings(string $body, string $separator): array
    {
        $handle = fopen('php://temp', 'r+');
        if ($handle === false) {
            throw new BridgeRequestException('Nie udało się odczytać pliku CSV.');
        }
        fwrite($handle, $body);
        rewind($handle);

        // Every argument spelled out, including $escape: PHP 8.4 deprecates
        // relying on the default because it is about to change, and the empty
        // string is the standards-correct value — real CSV has no escape
        // character, so a backslash in a title is a backslash.
        $column = self::csvColumns(fgetcsv($handle, 0, $separator, '"', '') ?: []);
        $field = static function (array $row, string $name) use ($column): string {
            $index = $column[$name] ?? null;
            $value = $index === null ? '' : trim((string) ($row[$index] ?? ''));
            // Our own export puts an apostrophe in front of a cell a spreadsheet
            // would run as a formula (CatalogActions::csvField); it is not part
            // of the title.
            return preg_match("/^'[=+@-]/", $value) === 1 ? substr($value, 1) : $value;
        };

        $entries = [];
        $truncated = false;
        while (($row = fgetcsv($handle, 0, $separator, '"', '')) !== false) {
            if (!is_array($row) || $row === [null]) {
                continue;
            }
            if (count($entries) >= self::MAX_ENTRIES) {
                $truncated = true;
                break;
            }
            $label = trim($field($row, 'artist') . ' - ' . $field($row, 'title'), ' -');
            $entry = self::entry(
                $field($row, 'media_item_id') !== '' ? self::ITEM_PREFIX . $field($row, 'media_item_id') : '',
                $label !== '' ? $label : $field($row, 'title'),
                self::cleanFingerprint($field($row, 'fingerprint')),
                $field($row, 'source')
            );
            $entry['rating'] = self::cleanRating($field($row, 'rating'));
            $entry['favorite'] = in_array(strtolower($field($row, 'favorite')), ['1', 'true', 'yes', 'tak'], true);
            if ($entry['rating'] === null && !$entry['favorite']) {
                continue;
            }
            $entries[] = $entry;
        }
        fclose($handle);
        return ['kind' => 'ratings', 'entries' => $entries, 'truncated' => $truncated];
    }

    /**
     * Our own ratings JSON, recognised by the name it writes into itself.
     *
     * @return array{kind:string,entries:list<array<string,mixed>>,truncated:bool}
     */
    private static function parseJsonRatings(string $body): array
    {
        try {
            $document = json_decode($body, true, 16, JSON_THROW_ON_ERROR);
        } catch (\JsonException) {
            throw new BridgeRequestException('Nie udało się odczytać pliku JSON.');
        }
        if (!is_array($document) || ($document['format'] ?? '') !== 'tryhackx-media-ratings') {
            throw new BridgeRequestException('To nie jest plik ocen z tego serwera.');
        }
        $entries = [];
        $truncated = false;
        foreach ((array) ($document['entries'] ?? []) as $row) {
            if (!is_array($row)) {
                continue;
            }
            if (count($entries) >= self::MAX_ENTRIES) {
                $truncated = true;
                break;
            }
            $label = trim(((string) ($row['artist'] ?? '')) . ' - ' . ((string) ($row['title'] ?? '')), ' -');
            $entry = self::entry(
                isset($row['media_item_id']) ? self::ITEM_PREFIX . (int) $row['media_item_id'] : '',
                $label,
                self::cleanFingerprint((string) ($row['fingerprint'] ?? '')),
                is_string($document['source'] ?? null) ? $document['source'] : null
            );
            $entry['rating'] = self::cleanRating((string) ($row['rating'] ?? ''));
            $entry['favorite'] = ($row['favorite'] ?? false) === true;
            if ($entry['rating'] === null && !$entry['favorite']) {
                continue;
            }
            $entries[] = $entry;
        }
        return ['kind' => 'ratings', 'entries' => $entries, 'truncated' => $truncated];
    }

    /**
     * One entry, reduced to what matching can use.
     *
     * An item's number says something only together with the `source` it was
     * written in, and of a foreign playlist's path only the name travels: the
     * library it points into is somebody else's.
     *
     * @return array<string, mixed>
     */
    private static function entry(string $reference, string $label, ?string $fingerprint, ?string $source): array
    {
        $reference = trim($reference);
        $itemId = null;
        $names = [];
        if (stripos($reference, self::ITEM_PREFIX) === 0) {
            $digits = substr($reference, strlen(self::ITEM_PREFIX));
            $itemId = ctype_digit($digits) ? (int) $digits : null;
        } elseif ($reference !== '') {
            $names = self::fileNames($reference);
        }
        return [
            'label' => mb_substr($label !== '' ? $label : ($names === [] ? $reference : $names[count($names) - 1]), 0, 512),
            'item_id' => $itemId,
            'source' => $source,
            'file_names' => $names,
            'fingerprint' => $fingerprint,
            'rating' => null,
            'favorite' => false,
        ];
    }

    /**
     * What the file may be called, likeliest first. An address is encoded and may carry a query; in a path a "?" and
     * a "%" are letters like any other, though some programs encode those too.
     *
     * @return list<string>
     */
    private static function fileNames(string $reference): array
    {
        $address = preg_match('#^[a-z][a-z0-9+.-]+://#i', $reference) === 1;
        $path = str_replace('\\', '/', $address ? substr($reference, 0, strcspn($reference, '?#')) : $reference);
        $name = substr((string) strrchr('/' . $path, '/'), 1);
        // A percent-encoded Latin-1 name (`Caf%E9.mp3`) decodes to bytes that are
        // not UTF-8, and the database refuses them on insert; scrubbing keeps
        // the rest of the name instead of failing the whole import.
        $decoded = mb_scrub(rawurldecode($name), 'UTF-8');
        return array_values(array_unique(array_filter($address ? [$decoded] : [$name, $decoded], static fn (string $name): bool => $name !== '')));
    }

    private static function cleanFingerprint(string $value): ?string
    {
        $value = strtolower(trim($value));
        return preg_match('/^[0-9a-f]{32}$/D', $value) === 1 ? $value : null;
    }

    /** A rating between 0.5 and 5, rounded to the half stars the interface uses. */
    private static function cleanRating(string $value): ?float
    {
        $value = str_replace(',', '.', trim($value));
        if ($value === '' || !is_numeric($value)) {
            return null;
        }
        $rating = round(((float) $value) * 2) / 2;
        if ($rating < 0.5 || $rating > 5.0) {
            return null;
        }
        return $rating;
    }
}
