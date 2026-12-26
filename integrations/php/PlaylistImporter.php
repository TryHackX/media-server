<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/**
 * Turning a parsed upload into catalogue entries a person has agreed to.
 *
 * Nothing an upload says reaches user_collection_items or user_ratings on its
 * own. It lands in playlist_imports first, matched as far as it can be matched,
 * and what could not be settled waits with its candidates until somebody picks
 * one. That is the same rule the genre lookup follows and for the same reason:
 * a wrong pick here is silent — the playlist simply plays the wrong recording,
 * and nothing on screen ever explains why.
 *
 * Three ways an entry finds its item, tried in this order because that is the
 * order of how much they prove:
 *
 *   1. **fingerprint** — the file itself, in any installation. Several items
 *      sharing one fingerprint means the same file is filed twice, which is an
 *      answer, not an ambiguity.
 *   2. **item id** — our own export coming home, and only then: the file has to
 *      carry this installation's mark. In any other the number is another title.
 *   3. **names** — somebody else's playlist: the file's name, then the artist and
 *      the title. One hit is a match, several are a question, none is a miss.
 */
final class PlaylistImporter
{
    /** Candidates offered per ambiguous entry; more than this is not a choice, it is a list. */
    private const MAX_CANDIDATES = 8;

    /** Entries the review screen gets at once; the rest are counted, and the answer says so. */
    private const REVIEW_LIMIT = 500;

    /** Imports one account may have waiting for review at a time. */
    private const MAX_OPEN_IMPORTS = 10;

    private const ROWS_AT_ONCE = 500;

    /** How long a finished import (applied or thrown away) is kept, and one nobody came back to. */
    private const CLOSED_KEEP_DAYS = 30;
    private const OPEN_KEEP_DAYS = 90;

    public function __construct(private readonly PDO $database, private readonly CatalogActions $actions)
    {
    }

    /**
     * Read an upload, match what it names, and park it for review.
     *
     * @return array<string, mixed>
     */
    public function start(LegacyIdentity $identity, string $body, string $sourceName, string $mediaKind): array
    {
        $mediaKind = in_array($mediaKind, ['music', 'movies'], true) ? $mediaKind : 'music';
        $this->actions->assertLibraryAccess($identity, $mediaKind);
        $this->prune();
        $open = $this->database->prepare(
            "SELECT COUNT(*) FROM playlist_imports WHERE user_id = :user_id AND status = 'review'"
        );
        $open->execute(['user_id' => $identity->userId]);
        if ((int) $open->fetchColumn() >= self::MAX_OPEN_IMPORTS) {
            throw new BridgeRequestException('Masz za dużo otwartych importów. Zastosuj albo odrzuć któryś z nich.');
        }

        $parsed = PlaylistParser::parse($body);
        if ($parsed['entries'] === []) {
            throw new BridgeRequestException('W pliku nie ma żadnych pozycji.');
        }
        if ($parsed['kind'] === 'playlist') {
            $this->actions->assertCanCreateCollections($identity);
        } else {
            // Said now, so nobody resolves a long file only to be refused at the
            // end; apply() checks again, and that check is the one that counts.
            $this->assertRatingRights($identity, $parsed['entries']);
        }
        $resolved = $this->match($parsed['entries'], $mediaKind);

        $matched = 0;
        foreach ($resolved as $entry) {
            if ($entry['state'] === 'matched') {
                $matched++;
            }
        }

        $this->database->beginTransaction();
        try {
            $insert = $this->database->prepare(
                'INSERT INTO playlist_imports
                   (user_id, kind, source_name, media_kind, collection_name, total_entries, matched_entries)
                 VALUES (:user_id, :kind, :source_name, :media_kind, :collection_name, :total, :matched)'
            );
            $insert->execute([
                'user_id' => $identity->userId,
                'kind' => $parsed['kind'],
                'source_name' => mb_substr($sourceName, 0, 255),
                'media_kind' => $mediaKind,
                'collection_name' => $parsed['kind'] === 'playlist' ? self::collectionName($sourceName) : null,
                'total' => count($resolved),
                'matched' => $matched,
            ]);
            $importId = (int) $this->database->lastInsertId();

            foreach (array_chunk($resolved, self::ROWS_AT_ONCE, true) as $chunk) {
                $values = [];
                foreach ($chunk as $position => $entry) {
                    array_push($values, $importId, $position, $entry['label'], $entry['fingerprint'], $entry['media_item_id'], $entry['matched_by'], $entry['state'],
                        $entry['candidates'] === [] ? null : json_encode($entry['candidates'], JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
                        $entry['rating'], $entry['favorite'] ? 1 : 0);
                }
                $this->database->prepare(
                    'INSERT INTO playlist_import_entries
                       (import_id, position, raw_label, raw_fingerprint, media_item_id, matched_by, state, candidates_json, rating, favorite)
                     VALUES ' . implode(', ', array_fill(0, count($chunk), '(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'))
                )->execute($values);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }

        return ['import_id' => $importId, 'truncated' => $parsed['truncated']] + $this->status($identity, $importId);
    }

    /**
     * Match every parsed entry against the catalogue.
     *
     * @param list<array<string, mixed>> $entries
     * @return list<array<string, mixed>>
     */
    private function match(array $entries, string $mediaKind): array
    {
        $byFingerprint = $this->itemsByFingerprint(
            array_values(array_filter(array_map(static fn (array $e): ?string => $e['fingerprint'], $entries))),
            $mediaKind
        );
        $installation = $this->actions->installation();
        $ownNumber = static fn (array $entry): int => $entry['source'] === $installation ? (int) $entry['item_id'] : 0;
        $ids = $this->existingIds(array_map($ownNumber, $entries), $mediaKind);
        $certain = static function (array $entry) use ($byFingerprint, $ids, $ownNumber): ?array {
            if ($entry['fingerprint'] !== null && isset($byFingerprint[$entry['fingerprint']])) {
                return [$byFingerprint[$entry['fingerprint']], 'fingerprint'];
            }
            $number = $ownNumber($entry);
            return isset($ids[$number]) ? [$number, 'item_id'] : null;
        };
        $library = $this->itemsByName(array_filter($entries, static fn (array $entry): bool => $certain($entry) === null), $mediaKind);

        $resolved = [];
        foreach ($entries as $entry) {
            $found = $certain($entry);
            $candidates = [];
            if ($found === null) {
                [$candidates, $by] = self::byName($entry, $library);
                if ($by !== null && count($candidates) === 1) {
                    $found = [$candidates[0]['id'], $by];
                    $candidates = [];
                }
            }
            $resolved[] = [
                'label' => $entry['label'],
                'fingerprint' => $entry['fingerprint'],
                'media_item_id' => $found[0] ?? null,
                'matched_by' => $found[1] ?? null,
                'state' => $found !== null ? 'matched' : ($candidates !== [] ? 'ambiguous' : 'missing'),
                'candidates' => array_slice($candidates, 0, self::MAX_CANDIDATES),
                'rating' => $entry['rating'],
                'favorite' => (bool) $entry['favorite'],
            ];
        }
        return $resolved;
    }

    /**
     * What an entry's names could mean here.
     *
     * @param array<string, mixed> $entry
     * @param array{file:array<string, list<array<string, mixed>>>,whole:array<string, list<array<string, mixed>>>,title:array<string, list<array<string, mixed>>>} $library
     * @return array{0:list<array<string, mixed>>,1:string|null} the candidates and what found them; null when even one of them is only a question
     */
    private static function byName(array $entry, array $library): array
    {
        $label = self::key((string) $entry['label']);
        foreach ($entry['file_names'] as $name) {
            $hits = $library['file'][self::key($name)] ?? [];
            if ($hits !== []) {
                // "01 - Intro.mp3" is in many albums; the artist and the title tell which one is meant.
                $same = array_intersect(array_column($hits, 'id'), array_column($library['whole'][$label] ?? [], 'id'));
                return [count($same) === 1 ? [$hits[array_key_first($same)]] : $hits, 'file_name'];
            }
        }
        return isset($library['whole'][$label]) ? [$library['whole'][$label], 'title'] : [$library['title'][$label] ?? [], null];
    }

    /** A name as people compare it: without case, accents and the separators file names use for spaces. */
    private static function key(string $name): string
    {
        // An "é" is one letter here and two on a Mac. The names of the HTML entities say which letter it is, without the intl extension.
        $plain = (string) preg_replace('/&([a-z])(?:acute|grave|circ|uml|cedil|tilde|ring|caron|breve|macr|dot|ogon|dblac|strok|slash);/i', '$1',
            htmlentities($name, ENT_NOQUOTES | ENT_HTML5, 'UTF-8'));
        return implode(' ', LibraryBrowser::words(html_entity_decode($plain, ENT_NOQUOTES | ENT_HTML5, 'UTF-8')));
    }

    /**
     * Items carrying one of the fingerprints, inside the import's library.
     *
     * The same library rule the other two lookups follow: a fingerprint is a
     * file, but the file still belongs to one library, and an upload made for
     * the music library must not resolve to — and so put a title from — the
     * film library, which the uploading account may not even have.
     *
     * @param list<string> $fingerprints
     * @return array<string, int>
     */
    private function itemsByFingerprint(array $fingerprints, string $mediaKind): array
    {
        $fingerprints = array_values(array_unique($fingerprints));
        if ($fingerprints === []) {
            return [];
        }
        $found = [];
        foreach (array_chunk($fingerprints, 500) as $chunk) {
            $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
            $statement = $this->database->prepare(
                "SELECT mi.content_fingerprint, MIN(mi.id)
                 FROM media_items mi
                 INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                 WHERE mi.deleted_at IS NULL
                   AND mi.catalog_status = 'ready'
                   AND mi.media_kind = ?
                   AND mr.media_kind IN (?, 'mixed')
                   AND mi.content_fingerprint IN ({$placeholders})
                 GROUP BY mi.content_fingerprint"
            );
            $statement->execute([$mediaKind === 'music' ? 'audio' : 'video', $mediaKind, ...$chunk]);
            $found += $statement->fetchAll(PDO::FETCH_KEY_PAIR);
        }
        return $found;
    }

    /**
     * What of the library answers to the names in these entries: to a file's
     * name, to an artist with a title, and to a title alone. No index can help
     * with any of them, so it is one pass over the library for the whole upload.
     *
     * @param array<int, array<string, mixed>> $entries
     * @return array{file:array<string, list<array<string, mixed>>>,whole:array<string, list<array<string, mixed>>>,title:array<string, list<array<string, mixed>>>}
     */
    private function itemsByName(array $entries, string $mediaKind): array
    {
        $found = ['file' => [], 'whole' => [], 'title' => []];
        if ($entries === []) {
            return $found;
        }
        $files = $labels = [];
        foreach ($entries as $entry) {
            $labels[self::key((string) $entry['label'])] = true;
            foreach ($entry['file_names'] as $name) {
                $files[self::key($name)] = true;
            }
        }
        unset($labels['']);
        $statement = $this->database->prepare(
            "SELECT mi.id, mi.relative_path, COALESCE(mo.title, mi.title, '') AS title,
                    COALESCE(mo.artist, mi.artist, '') AS artist
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND mi.media_kind = :media_kind
               AND mr.media_kind IN (:root_kind, 'mixed')
             ORDER BY mi.id"
        );
        $statement->bindValue(':media_kind', $mediaKind === 'music' ? 'audio' : 'video', PDO::PARAM_STR);
        $statement->bindValue(':root_kind', $mediaKind, PDO::PARAM_STR);
        $statement->execute();

        while (($row = $statement->fetch(PDO::FETCH_ASSOC)) !== false) {
            $file = self::key(substr((string) strrchr('/' . $row['relative_path'], '/'), 1));
            $title = self::key((string) $row['title']);
            $whole = self::key($row['artist'] . ' ' . $row['title']);
            if (isset($files[$file])) {
                $found['file'][$file][] = self::candidate($row);
            }
            if (isset($labels[$whole])) {
                $found['whole'][$whole][] = self::candidate($row);
            } elseif (isset($labels[$title])) {
                $found['title'][$title][] = self::candidate($row);
            }
        }
        return $found;
    }

    /**
     * @param list<int> $ids
     * @return array<int, true>
     */
    private function existingIds(array $ids, string $mediaKind): array
    {
        $ids = array_values(array_unique(array_filter($ids, static fn (int $id): bool => $id > 0)));
        if ($ids === []) {
            return [];
        }
        $found = [];
        foreach (array_chunk($ids, 1000) as $chunk) {
            $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
            $statement = $this->database->prepare(
                "SELECT mi.id FROM media_items mi
                 INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                 WHERE mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                   AND mi.media_kind = ?
                   AND mr.media_kind IN (?, 'mixed')
                   AND mi.id IN ({$placeholders})"
            );
            $statement->execute([$mediaKind === 'music' ? 'audio' : 'video', $mediaKind, ...$chunk]);
            foreach ($statement->fetchAll(PDO::FETCH_COLUMN) as $id) {
                $found[(int) $id] = true;
            }
        }
        return $found;
    }

    /** @param array<string, mixed> $row */
    private static function candidate(array $row): array
    {
        // The folder, not the full path: enough for a person to tell two files
        // with the same name apart, without printing the library's layout.
        $path = str_replace('\\', '/', (string) ($row['relative_path'] ?? ''));
        $position = strrpos($path, '/');
        return [
            'id' => (int) $row['id'],
            'title' => (string) $row['title'],
            'artist' => (string) $row['artist'],
            'folder' => $position === false ? '' : mb_substr(substr($path, 0, $position), -80),
        ];
    }

    /**
     * What the review screen shows for one import.
     *
     * @return array<string, mixed>
     */
    public function status(LegacyIdentity $identity, int $importId): array
    {
        $import = $this->ownImport($identity, $importId);
        $statement = $this->database->prepare(
            'SELECT id, position, raw_label, media_item_id, matched_by, state, candidates_json, rating, favorite
             FROM playlist_import_entries
             WHERE import_id = :import_id
             ORDER BY FIELD(state, "ambiguous", "missing", "matched", "skipped"), position
             LIMIT ' . self::REVIEW_LIMIT
        );
        $statement->execute(['import_id' => $importId]);
        $entries = array_map(
            static function (array $row): array {
                $candidates = $row['candidates_json'] === null
                    ? []
                    : (json_decode((string) $row['candidates_json'], true) ?: []);
                return [
                    'id' => (int) $row['id'],
                    'position' => (int) $row['position'],
                    'label' => (string) $row['raw_label'],
                    'media_item_id' => $row['media_item_id'] === null ? null : (int) $row['media_item_id'],
                    'matched_by' => $row['matched_by'],
                    'state' => (string) $row['state'],
                    'candidates' => is_array($candidates) ? $candidates : [],
                    'rating' => $row['rating'] === null ? null : (float) $row['rating'],
                    'favorite' => (int) $row['favorite'] === 1,
                ];
            },
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );

        $counts = ['matched' => 0, 'ambiguous' => 0, 'missing' => 0, 'skipped' => 0];
        $totals = $this->database->prepare(
            'SELECT state, COUNT(*) AS entries FROM playlist_import_entries WHERE import_id = :import_id GROUP BY state'
        );
        $totals->execute(['import_id' => $importId]);
        foreach ($totals->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $counts[(string) $row['state']] = (int) $row['entries'];
        }

        return [
            'id' => (int) $import['id'],
            'kind' => (string) $import['kind'],
            'media_kind' => (string) $import['media_kind'],
            'source_name' => (string) $import['source_name'],
            'collection_name' => $import['collection_name'],
            'status' => (string) $import['status'],
            'total_entries' => (int) $import['total_entries'],
            'counts' => $counts,
            'entries' => $entries,
            // The review list stops at REVIEW_LIMIT, unresolved entries first;
            // the counts above are always the whole import.
            'entries_truncated' => array_sum($counts) > count($entries),
            'entries_limit' => self::REVIEW_LIMIT,
        ];
    }

    /**
     * Settle one entry by hand: take a candidate, or leave it out.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function resolve(LegacyIdentity $identity, array $payload): array
    {
        $entryId = filter_var($payload['entry_id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        if (!is_int($entryId)) {
            throw new BridgeRequestException();
        }
        $statement = $this->database->prepare(
            'SELECT e.id, e.import_id, e.candidates_json, i.user_id, i.status
             FROM playlist_import_entries e
             INNER JOIN playlist_imports i ON i.id = e.import_id
             WHERE e.id = :entry_id LIMIT 1'
        );
        $statement->execute(['entry_id' => $entryId]);
        $entry = $statement->fetch(PDO::FETCH_ASSOC);
        if ($entry === false || (int) $entry['user_id'] !== $identity->userId) {
            throw new CatalogItemNotFoundException('Nie znaleziono takiej pozycji.');
        }
        if ((string) $entry['status'] !== 'review') {
            throw new BridgeRequestException('Ten import został już zamknięty.');
        }

        if (($payload['decision'] ?? 'choose') === 'skip') {
            $this->database
                ->prepare("UPDATE playlist_import_entries SET state = 'skipped', media_item_id = NULL WHERE id = :id")
                ->execute(['id' => $entryId]);
            return ['success' => true, 'state' => 'skipped'];
        }

        $chosen = filter_var($payload['media_item_id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        $candidates = $entry['candidates_json'] === null
            ? []
            : (json_decode((string) $entry['candidates_json'], true) ?: []);
        $allowed = [];
        foreach (is_array($candidates) ? $candidates : [] as $candidate) {
            if (is_array($candidate) && isset($candidate['id'])) {
                $allowed[(int) $candidate['id']] = true;
            }
        }
        // Only one of the candidates the server itself offered. Accepting any id
        // the client sends would let an upload reach a file it never named.
        if (!is_int($chosen) || !isset($allowed[$chosen])) {
            throw new BridgeRequestException('Ta pozycja nie była wśród propozycji.');
        }
        $this->database
            ->prepare("UPDATE playlist_import_entries
                       SET state = 'matched', media_item_id = :item_id, matched_by = 'manual'
                       WHERE id = :id")
            ->execute(['item_id' => $chosen, 'id' => $entryId]);
        return ['success' => true, 'state' => 'matched'];
    }

    /**
     * Write what was agreed: a new playlist, or this account's ratings.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function apply(LegacyIdentity $identity, int $importId, array $payload): array
    {
        $import = $this->ownImport($identity, $importId);
        // The items were matched inside this library; writing them still needs it.
        $this->actions->assertLibraryAccess($identity, (string) $import['media_kind']);
        $name = self::optionalName($payload['name'] ?? null) ?? (string) ($import['collection_name'] ?? 'Import');

        // Claimed under a row lock, and the whole write in that one
        // transaction. Read-then-write let two "apply" clicks (a double click,
        // a retried request) both see "review" and each make a playlist; now
        // the second waits for the first and then finds the import applied.
        $this->database->beginTransaction();
        try {
            $claim = $this->database->prepare(
                'SELECT status, kind, collection_id FROM playlist_imports WHERE id = :id FOR UPDATE'
            );
            $claim->execute(['id' => $importId]);
            $locked = $claim->fetch(PDO::FETCH_ASSOC);
            if (!is_array($locked)) {
                throw new CatalogItemNotFoundException('Nie znaleziono takiego importu.');
            }
            $statement = $this->database->prepare(
                "SELECT media_item_id, rating, favorite FROM playlist_import_entries
                 WHERE import_id = :import_id AND state = 'matched' AND media_item_id IS NOT NULL
                 ORDER BY position"
            );
            $statement->execute(['import_id' => $importId]);
            $rows = $statement->fetchAll(PDO::FETCH_ASSOC);
            // A list holds a title once, and an account rates it once, however often the file names it.
            $written = count(array_unique(array_column($rows, 'media_item_id')));
            $counted = ['written' => $written, 'duplicates' => count($rows) - $written];
            if ((string) $locked['status'] === 'applied') {
                // Already done: the same answer as the first time, nothing written.
                $this->database->commit();
                return $counted + [
                    'success' => true,
                    'kind' => (string) $locked['kind'],
                    'already_applied' => true,
                ] + ((string) $locked['kind'] === 'playlist'
                    ? ['collection_id' => $locked['collection_id'] === null ? null : (int) $locked['collection_id']]
                    : []);
            }
            if ((string) $locked['status'] !== 'review') {
                throw new BridgeRequestException('Ten import został już zamknięty.');
            }
            if ($rows === []) {
                throw new BridgeRequestException('Nie ma czego zapisać — żadna pozycja nie została dopasowana.');
            }
            if ((string) $locked['kind'] === 'ratings') {
                $this->applyRatings($identity, $rows);
                $this->closeImport($importId, null);
                $this->database->commit();
                return $counted + ['success' => true, 'kind' => 'ratings'];
            }
            $collectionId = $this->applyPlaylist($identity, $name, (string) $import['media_kind'], $rows);
            $this->closeImport($importId, $collectionId);
            $this->database->commit();
        } catch (\Throwable $error) {
            if ($this->database->inTransaction()) {
                $this->database->rollBack();
            }
            throw $error;
        }
        return $counted + ['success' => true, 'kind' => 'playlist', 'collection_id' => $collectionId];
    }

    /**
     * The same rights as rating by hand, asked only for what the rows actually
     * carry: a file of favourites needs `can_favorite`, not `can_rate`.
     *
     * @param list<array<string, mixed>> $rows
     */
    private function assertRatingRights(LegacyIdentity $identity, array $rows): void
    {
        $rates = false;
        $favourites = false;
        foreach ($rows as $row) {
            $rates = $rates || (($row['rating'] ?? null) !== null);
            $favourites = $favourites || ((int) ($row['favorite'] ?? 0) === 1 || ($row['favorite'] ?? false) === true);
        }
        if ($rates) {
            $this->actions->assertCanRate($identity);
        }
        if ($favourites) {
            $this->actions->assertCanFavorite($identity);
        }
    }

    /** @param list<array<string, mixed>> $rows */
    private function applyRatings(LegacyIdentity $identity, array $rows): void
    {
        $this->assertRatingRights($identity, $rows);
        // This account's ratings and nobody else's. Writing an imported file
        // onto another account would be a way to speak in their name, which is
        // not a setting anybody should be able to turn on.
        $statement = $this->database->prepare(
            'INSERT INTO user_ratings (user_id, media_item_id, rating, favorite)
             VALUES (:user_id, :item_id, :rating, :favorite)
             ON DUPLICATE KEY UPDATE rating = COALESCE(VALUES(rating), rating),
                                     favorite = GREATEST(favorite, VALUES(favorite))'
        );
        // An import adds what the file says; it takes nothing away. A file of
        // ratings carries no favourites and a file of favourites no ratings,
        // and writing both columns from every row made the first kind clear
        // every favourite it touched and the second null every rating.
        // Inside apply()'s transaction, which owns commit and rollback.
        foreach ($rows as $row) {
            $statement->execute([
                'user_id' => $identity->userId,
                'item_id' => (int) $row['media_item_id'],
                'rating' => $row['rating'] === null ? null : (float) $row['rating'],
                'favorite' => (int) $row['favorite'] === 1 ? 1 : 0,
            ]);
        }
    }

    /** @param list<array<string, mixed>> $rows */
    private function applyPlaylist(LegacyIdentity $identity, string $name, string $mediaKind, array $rows): int
    {
        // A hand-arranged list, never a smart one: a smart list's contents are
        // computed from a rule, so there would be nowhere to put these.
        $created = $this->actions->createCollection($identity, [
            'name' => $name,
            'description' => '',
            'media_kind' => $mediaKind,
            'rules' => null,
        ]);
        $collectionId = (int) ($created['id'] ?? 0);
        if ($collectionId < 1) {
            throw new BridgeRequestException('Nie udało się utworzyć playlisty.');
        }
        // Inside apply()'s transaction, together with the playlist row itself.
        foreach (array_chunk(array_values(array_unique(array_column($rows, 'media_item_id'))), self::ROWS_AT_ONCE, true) as $chunk) {
            $values = [];
            foreach ($chunk as $position => $itemId) {
                array_push($values, $collectionId, $itemId, $position + 1);
            }
            $this->database->prepare('INSERT INTO user_collection_items (collection_id, media_item_id, position) VALUES '
                . implode(', ', array_fill(0, count($chunk), '(?, ?, ?)')))->execute($values);
        }
        return $collectionId;
    }

    /**
     * Forget imports nobody needs any more.
     *
     * Nothing ever deleted one: every upload, applied or thrown away, kept its
     * rows for good. What was applied lives on as
     * the playlist or the ratings it wrote; the import itself is only the
     * review screen's memory. Its entries go with it (ON DELETE CASCADE).
     */
    private function prune(): void
    {
        $this->database->exec(
            "DELETE FROM playlist_imports
              WHERE (status <> 'review' AND updated_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL "
            . self::CLOSED_KEEP_DAYS . " DAY))
                 OR (status = 'review' AND updated_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL "
            . self::OPEN_KEEP_DAYS . ' DAY))'
        );
    }

    /** Throw the whole thing away without writing anything. */
    public function discard(LegacyIdentity $identity, int $importId): array
    {
        $this->ownImport($identity, $importId);
        $this->database
            ->prepare("UPDATE playlist_imports SET status = 'discarded' WHERE id = :id")
            ->execute(['id' => $importId]);
        return ['success' => true];
    }

    /**
     * Imports this account still has open.
     *
     * @return list<array<string, mixed>>
     */
    public function pending(LegacyIdentity $identity): array
    {
        $statement = $this->database->prepare(
            "SELECT id, kind, source_name, media_kind, total_entries, matched_entries, created_at
             FROM playlist_imports
             WHERE user_id = :user_id AND status = 'review'
             ORDER BY id DESC LIMIT 20"
        );
        $statement->execute(['user_id' => $identity->userId]);
        return array_map(
            static fn (array $row): array => [
                'id' => (int) $row['id'],
                'kind' => (string) $row['kind'],
                'source_name' => (string) $row['source_name'],
                'media_kind' => (string) $row['media_kind'],
                'total_entries' => (int) $row['total_entries'],
                'matched_entries' => (int) $row['matched_entries'],
                'created_at' => (string) $row['created_at'],
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /** @return array<string, mixed> */
    private function ownImport(LegacyIdentity $identity, int $importId): array
    {
        $statement = $this->database->prepare('SELECT * FROM playlist_imports WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $importId]);
        $import = $statement->fetch(PDO::FETCH_ASSOC);
        // An import belongs to whoever uploaded it. Not an administrator's
        // business either: it holds their ratings.
        if ($import === false || (int) $import['user_id'] !== $identity->userId) {
            throw new CatalogItemNotFoundException('Nie znaleziono takiego importu.');
        }
        return $import;
    }

    private function closeImport(int $importId, ?int $collectionId): void
    {
        $this->database
            ->prepare("UPDATE playlist_imports SET status = 'applied', collection_id = :collection_id WHERE id = :id")
            ->execute(['collection_id' => $collectionId, 'id' => $importId]);
    }

    private static function optionalName(mixed $value): ?string
    {
        if (!is_string($value)) {
            return null;
        }
        $name = trim(preg_replace('/\s+/u', ' ', $value) ?? '');
        return $name === '' ? null : mb_substr($name, 0, 191);
    }

    /** A playlist name taken from the uploaded file's name, minus its extension. */
    private static function collectionName(string $sourceName): string
    {
        $base = preg_replace('/\.[A-Za-z0-9]{1,5}$/D', '', $sourceName) ?? $sourceName;
        $base = trim(preg_replace('/[^\p{L}\p{N} _-]+/u', ' ', $base) ?? '');
        $base = trim((string) preg_replace('/\s+/u', ' ', $base));
        return $base === '' ? 'Import' : mb_substr($base, 0, 191);
    }
}
