<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Films whose genre and year the lookup was not sure of, and what a person decided about them. */
final class TitleReview
{
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->trail = new AuditLog($database);
    }

    /**
     * The review queue folded up by the folder each work sits in.
     *
     * @return array<string, mixed>
     */
    public function titleLookupFolders(Identity $identity, string $status = 'review'): array
    {
        Access::assertAdmin($identity);
        $status = Input::enumValue($status, ['review', 'none', 'failed', 'pending', 'all']);
        $where = $status === 'all' ? "mtl.status IN ('review', 'none', 'failed', 'pending')" : 'mtl.status = :status';
        $statement = $this->database->prepare(
            "SELECT SUBSTRING_INDEX(mi.relative_path, '/', 1) AS folder,
                    COUNT(DISTINCT mtl.id) AS works,
                    COUNT(DISTINCT mi.id) AS files,
                    SUBSTRING_INDEX(GROUP_CONCAT(DISTINCT mtl.query_title ORDER BY mtl.id SEPARATOR '\n'), '\n', 4) AS samples
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE {$where}
             GROUP BY folder
             HAVING works > 1
             ORDER BY works DESC
             LIMIT 60"
        );
        if ($status !== 'all') {
            $statement->bindValue(':status', $status, PDO::PARAM_STR);
        }
        $statement->execute();
        $folders = array_map(
            static fn (array $row): array => [
                'folder' => (string) $row['folder'],
                'works' => (int) $row['works'],
                'files' => (int) $row['files'],
                'samples' => array_slice(array_filter(explode("\n", (string) ($row['samples'] ?? ''))), 0, 4),
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
        return ['folders' => $folders, 'genres' => $this->genreDictionary()];
    }

    /**
     * The individual works inside one folder, so years can differ per episode.
     *
     * @return array<string, mixed>
     */
    public function titleLookupFolderWorks(
        Identity $identity,
        string $folder,
        string $status = 'review'
    ): array {
        Access::assertAdmin($identity);
        if (trim($folder) === '' || mb_strlen($folder) > 512) {
            throw new BridgeRequestException();
        }
        $status = Input::enumValue($status, ['review', 'none', 'failed', 'pending']);
        $statement = $this->database->prepare(
            "SELECT mtl.id, mtl.query_title, mtl.query_year, mtl.item_count,
                    MIN(mi.relative_path) AS sample_path,
                    MAX(mi.release_year) AS current_year
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND SUBSTRING_INDEX(mi.relative_path, '/', 1) = :folder
             GROUP BY mtl.id, mtl.query_title, mtl.query_year, mtl.item_count
             ORDER BY sample_path
             LIMIT 500"
        );
        $statement->execute(['status' => $status, 'folder' => $folder]);
        // A cartoon anthology alone is 515 works, so the list of 500 is cut on
        // a real library; how many there are travels with it.
        $count = $this->database->prepare(
            "SELECT COUNT(DISTINCT mtl.id)
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND SUBSTRING_INDEX(mi.relative_path, '/', 1) = :folder"
        );
        $count->execute(['status' => $status, 'folder' => $folder]);
        $total = (int) $count->fetchColumn();
        return [
            'folder' => $folder,
            'total' => $total,
            'truncated' => $total > 500,
            'works' => array_map(
                static fn (array $row): array => [
                    'id' => (int) $row['id'],
                    'title' => (string) $row['query_title'],
                    'path' => (string) $row['sample_path'],
                    'item_count' => (int) $row['item_count'],
                    'year' => $row['current_year'] === null ? null : (int) $row['current_year'],
                ],
                $statement->fetchAll(PDO::FETCH_ASSOC)
            ),
        ];
    }

    /**
     * Set one genre and year across every unsettled work in a folder.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function decideTitleLookupFolder(Identity $identity, array $payload): array
    {
        Access::assertAdmin($identity);
        $folder = $payload['folder'] ?? null;
        if (!is_string($folder) || trim($folder) === '' || mb_strlen($folder) > 512) {
            throw new BridgeRequestException();
        }
        $status = Input::enumValue($payload['status'] ?? 'review', ['review', 'none', 'failed', 'pending']);
        $genreIds = CollectionRules::genreIdList($payload['genres'] ?? null);
        $year = filter_var(
            $payload['year'] ?? null,
            FILTER_VALIDATE_INT,
            ['options' => ['min_range' => 1888, 'max_range' => 2049]]
        );
        // Years typed against individual works, as {lookup_id: year}.
        $perWork = [];
        foreach ((array) ($payload['years'] ?? []) as $lookupId => $value) {
            $id = (int) $lookupId;
            $parsed = filter_var($value, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1888, 'max_range' => 2049]]);
            if ($id > 0 && is_int($parsed)) {
                $perWork[$id] = $parsed;
            }
        }
        if ($genreIds === [] && !is_int($year) && $perWork === []) {
            throw new BridgeRequestException('Wybierz gatunek albo podaj rok.');
        }

        // Which works, and which files under them.
        $statement = $this->database->prepare(
            "SELECT mtl.id AS lookup_id, mi.id AS item_id
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND mtl.source <> 'manual'
               AND EXISTS (SELECT 1 FROM media_items here
                            WHERE here.root_id = mtl.root_id AND here.title_subject_hash = mtl.subject_hash
                              AND here.media_kind = 'video' AND here.deleted_at IS NULL
                              AND SUBSTRING_INDEX(here.relative_path, '/', 1) = :folder)"
        );
        $statement->execute(['status' => $status, 'folder' => $folder]);
        $lookupIds = [];
        $itemIds = [];
        $itemsByLookup = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $lookupIds[(int) $row['lookup_id']] = true;
            $itemIds[(int) $row['item_id']] = true;
            $itemsByLookup[(int) $row['lookup_id']][] = (int) $row['item_id'];
        }
        if ($itemIds === []) {
            throw new BridgeRequestException('W tym folderze nie ma nic do ustawienia.');
        }
        $lookupIds = array_keys($lookupIds);
        $itemIds = array_keys($itemIds);

        $this->database->beginTransaction();
        try {
            foreach (array_chunk($itemIds, 500) as $chunk) {
                $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
                if (is_int($year)) {
                    $this->database
                        ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual'
                                   WHERE id IN ({$placeholders})")
                        ->execute([$year, ...$chunk]);
                }
                // Genres are replaced only by a decision that names some.
                if ($genreIds !== []) {
                    $this->database
                        ->prepare("DELETE FROM media_item_genres WHERE media_item_id IN ({$placeholders})")
                        ->execute($chunk);
                    $values = [];
                    $parameters = [];
                    foreach ($chunk as $itemId) {
                        foreach ($genreIds as $genreId) {
                            $values[] = '(?, ?, ' . "'manual'" . ')';
                            $parameters[] = $itemId;
                            $parameters[] = $genreId;
                        }
                    }
                    $this->database
                        ->prepare('INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source) VALUES '
                            . implode(', ', $values))
                        ->execute($parameters);
                }
            }
            // A year typed against one work wins over the folder's, because it
            // was typed later and about something narrower.
            foreach ($perWork as $lookupId => $workYear) {
                $items = $itemsByLookup[$lookupId] ?? [];
                if ($items === []) {
                    continue;
                }
                $placeholders = implode(', ', array_fill(0, count($items), '?'));
                $this->database
                    ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual'
                               WHERE id IN ({$placeholders})")
                    ->execute([$workYear, ...$items]);
            }
            // The works leave the queue when their genre was decided; a year
            // says nothing about the genre, so with years alone they stay.
            foreach ($genreIds === [] ? [] : array_chunk($lookupIds, 500) as $chunk) {
                $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
                $this->database
                    ->prepare("UPDATE media_title_lookups
                               SET status = 'matched', source = 'manual', confidence = 100,
                                   external_id = NULL, external_url = NULL, matched_title = NULL, matched_year = NULL,
                                   decided_by = ?, decided_at = CURRENT_TIMESTAMP(6)
                               WHERE id IN ({$placeholders})")
                    ->execute([$identity->userId, ...$chunk]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }

        $this->trail->audit($identity->userId, 'catalog.title_lookup_folder', 'media_title_lookup', null, [
            'folder' => $folder,
            'works' => count($lookupIds),
            'files' => count($itemIds),
            'genres' => $genreIds !== [],
        ]);
        return [
            'success' => true,
            'works' => count($lookupIds),
            'files' => count($itemIds),
            // False when only years were given: the works are still in the queue.
            'closed' => $genreIds !== [],
        ];
    }

    /**
     * Works whose genre the lookup could not settle, with what it did find.
     *
     * @return array<string, mixed>
     */
    public function titleLookups(
        Identity $identity,
        string $status = 'review',
        int $page = 1,
        int $limit = 25
    ): array {
        Access::assertAdmin($identity);
        if ($page < 1 || $page > 10000 || $limit < 1 || $limit > 100) {
            throw new BridgeRequestException();
        }
        $status = Input::enumValue($status, ['review', 'none', 'failed', 'matched', 'pending', 'skipped', 'all']);
        $where = $status === 'all' ? '1 = 1' : 'mtl.status = :status';
        $params = $status === 'all' ? [] : ['status' => $status];

        $totals = $this->database->query(
            'SELECT status, COUNT(*) AS entries FROM media_title_lookups GROUP BY status'
        )->fetchAll(PDO::FETCH_ASSOC);
        $counts = [];
        foreach ($totals as $row) {
            $counts[(string) $row['status']] = (int) $row['entries'];
        }

        $countStatement = $this->database->prepare(
            "SELECT COUNT(*) FROM media_title_lookups mtl WHERE {$where}"
        );
        $countStatement->execute($params);
        $total = (int) $countStatement->fetchColumn();

        $statement = $this->database->prepare(
            "SELECT mtl.id, mtl.subject_key, mtl.is_episode, mtl.query_title, mtl.query_year,
                    mtl.status, mtl.external_id, mtl.external_url, mtl.matched_title, mtl.matched_year,
                    mtl.confidence, mtl.item_count, mtl.reasons_json, mtl.candidates_json,
                    mtl.last_error, mtl.checked_at, mtl.decided_at, u.username AS decided_by,
                    -- Where the work actually sits. The subject key alone is a
                    -- bare file name, which nobody can find on a disk once the
                    -- library is a few hundred folders deep.
                    (SELECT MIN(mi.relative_path) FROM media_items mi
                      WHERE mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
                        AND mi.media_kind = 'video' AND mi.deleted_at IS NULL) AS sample_path
             FROM media_title_lookups mtl
             LEFT JOIN users u ON u.id = mtl.decided_by
             WHERE {$where}
             ORDER BY mtl.confidence DESC, mtl.id ASC
             LIMIT :row_limit OFFSET :row_offset"
        );
        foreach ($params as $name => $value) {
            $statement->bindValue(':' . $name, $value, PDO::PARAM_STR);
        }
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', ($page - 1) * $limit, PDO::PARAM_INT);
        $statement->execute();

        // Filmweb's genre numbers are not this catalogue's, though both begin at one: read as ours, its "Horror" is "Dokumentalny".
        $byFilmweb = [];
        foreach ($this->genreDictionary() as $genre) {
            if ($genre['filmweb_id'] !== null) {
                $byFilmweb[(int) $genre['filmweb_id']] = $genre;
            }
        }

        $entries = array_map(
            static function (array $row) use ($byFilmweb): array {
                $candidates = $row['candidates_json'] === null
                    ? []
                    : (json_decode((string) $row['candidates_json'], true) ?: []);
                foreach ($candidates as $index => $candidate) {
                    if (!is_array($candidate)) {
                        continue;
                    }
                    $named = [];
                    foreach ((array) ($candidate['genre_ids'] ?? []) as $filmwebId) {
                        $match = $byFilmweb[(int) $filmwebId] ?? null;
                        if ($match !== null) {
                            $named[] = ['slug' => $match['slug'], 'name_pl' => $match['name_pl'], 'name_en' => $match['name_en']];
                        }
                    }
                    $candidates[$index]['genres'] = $named;
                }
                $reasons = $row['reasons_json'] === null
                    ? []
                    : (json_decode((string) $row['reasons_json'], true) ?: []);
                return [
                    'id' => (int) $row['id'],
                    'subject' => (string) $row['subject_key'],
                    'path' => (string) ($row['sample_path'] ?? ''),
                    'is_episode' => (int) $row['is_episode'] === 1,
                    'query_title' => (string) $row['query_title'],
                    'query_year' => $row['query_year'] === null ? null : (int) $row['query_year'],
                    'status' => (string) $row['status'],
                    'external_url' => $row['external_url'],
                    'matched_title' => $row['matched_title'],
                    'matched_year' => $row['matched_year'] === null ? null : (int) $row['matched_year'],
                    'confidence' => (int) $row['confidence'],
                    'item_count' => (int) $row['item_count'],
                    'reasons' => is_array($reasons) ? $reasons : [],
                    'candidates' => is_array($candidates) ? $candidates : [],
                    'last_error' => $row['last_error'] === null ? null : IndexingStatus::toldNote((string) $row['last_error']),
                    'checked_at' => $row['checked_at'],
                    'decided_at' => $row['decided_at'],
                    'decided_by' => $row['decided_by'],
                ];
            },
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );

        return [
            'entries' => $entries,
            'page' => $page,
            'limit' => $limit,
            'total' => $total,
            'counts' => $counts,
            'genres' => $this->genreDictionary(),
        ];
    }

    /**
     * Settle one uncertain lookup by hand.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function decideTitleLookup(Identity $identity, array $payload): array
    {
        Access::assertAdmin($identity);
        $id = filter_var($payload['id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        if (!is_int($id)) {
            throw new BridgeRequestException();
        }
        $decision = Input::enumValue($payload['decision'] ?? 'confirm', ['confirm', 'skip', 'manual']);

        $statement = $this->database->prepare(
            'SELECT id, root_id, subject_hash, is_episode, status, candidates_json FROM media_title_lookups WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $id]);
        $lookup = $statement->fetch(PDO::FETCH_ASSOC);
        if ($lookup === false) {
            throw new CatalogItemNotFoundException('Nie znaleziono takiego dopasowania.');
        }

        if ($decision === 'skip') {
            return $this->settleLookup($identity, $lookup, 'skipped', [], null);
        }

        if ($decision === 'manual') {
            $genreIds = CollectionRules::genreIdList($payload['genres'] ?? null);
            $year = filter_var($payload['year'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1888, 'max_range' => 2049]]);
            if ($genreIds === [] && !is_int($year)) {
                throw new BridgeRequestException('Wybierz gatunek albo podaj rok.');
            }
            // A year says nothing about the genre: alone it leaves the genres as they are, and the question open.
            return $this->settleLookup($identity, $lookup, $genreIds === [] ? null : 'matched', $genreIds ?: null, is_int($year) ? $year : null);
        }

        $filmwebId = filter_var($payload['filmweb_id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        $candidates = $lookup['candidates_json'] === null
            ? []
            : (json_decode((string) $lookup['candidates_json'], true) ?: []);
        $chosen = null;
        foreach (is_array($candidates) ? $candidates : [] as $candidate) {
            if (is_array($candidate) && (int) ($candidate['filmweb_id'] ?? 0) === $filmwebId) {
                $chosen = $candidate;
                break;
            }
        }
        if ($chosen === null) {
            throw new BridgeRequestException('Ta pozycja nie była wśród propozycji.');
        }
        $genreIds = $this->genreIdsForFilmweb(array_map('intval', (array) ($chosen['genre_ids'] ?? [])));
        // The year of a series is the one it began in, and says nothing about an episode of it.
        $year = (int) $lookup['is_episode'] === 1 ? 0 : (int) ($chosen['year'] ?? 0);
        return $this->settleLookup($identity, $lookup, 'matched', $genreIds ?: null, $year > 0 ? $year : null, $chosen);
    }

    /**
     * Write what was decided about a work: on its files, and on the question itself.
     *
     * @param array<string, mixed> $lookup
     * @param string|null $status what becomes of the question; null leaves it open
     * @param array<int, int>|null $genreIds null leaves the genres as they are
     * @param array<string, mixed>|null $chosen the candidate that was confirmed
     * @return array{success:bool,status:string,closed:bool}
     */
    private function settleLookup(Identity $identity, array $lookup, ?string $status, ?array $genreIds, ?int $year, ?array $chosen = null): array
    {
        $this->database->beginTransaction();
        try {
            $this->writeItemGenres((int) $lookup['root_id'], (string) $lookup['subject_hash'], $genreIds, $year);
            if ($status !== null) {
                $this->closeLookup((int) $lookup['id'], $status, $identity, $chosen);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'status' => $status ?? (string) $lookup['status'], 'closed' => $status !== null];
    }

    /** @return list<array{id:int,slug:string,name_pl:string,name_en:string}> */
    private function genreDictionary(): array
    {
        $rows = $this->database
            ->query('SELECT id, slug, name_pl, name_en, filmweb_id FROM media_genres ORDER BY name_pl ASC')
            ->fetchAll(PDO::FETCH_ASSOC);
        return array_map(
            static fn (array $row): array => [
                'id' => (int) $row['id'],
                'slug' => (string) $row['slug'],
                'name_pl' => (string) $row['name_pl'],
                'name_en' => (string) $row['name_en'],
                'filmweb_id' => $row['filmweb_id'] === null ? null : (int) $row['filmweb_id'],
            ],
            $rows
        );
    }

    /**
     * @param list<int> $filmwebIds
     * @return list<int>
     */
    private function genreIdsForFilmweb(array $filmwebIds): array
    {
        $filmwebIds = array_values(array_filter($filmwebIds, static fn (int $id): bool => $id > 0));
        if ($filmwebIds === []) {
            return [];
        }
        $placeholders = implode(', ', array_fill(0, count($filmwebIds), '?'));
        $statement = $this->database->prepare(
            "SELECT id FROM media_genres WHERE filmweb_id IN ({$placeholders})"
        );
        $statement->execute($filmwebIds);
        return array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
    }

    /**
     * Put a decided genre set and year onto every file of one work.
     *
     * @param list<int> $genreIds
     */
    private function writeItemGenres(int $rootId, string $subjectHash, ?array $genreIds, ?int $year): void
    {
        $statement = $this->database->prepare(
            "SELECT id FROM media_items
             WHERE root_id = :root_id AND title_subject_hash = :subject_hash
               AND media_kind = 'video' AND deleted_at IS NULL"
        );
        $statement->bindValue(':root_id', $rootId, PDO::PARAM_INT);
        $statement->bindValue(':subject_hash', $subjectHash, PDO::PARAM_LOB);
        $statement->execute();
        $itemIds = array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
        if ($itemIds === []) {
            return;
        }
        $placeholders = implode(', ', array_fill(0, count($itemIds), '?'));
        if ($year !== null) {
            $this->database
                ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual' WHERE id IN ({$placeholders})")
                ->execute([$year, ...$itemIds]);
        }
        if ($genreIds === null) {
            return;
        }
        $this->database
            ->prepare("DELETE FROM media_item_genres WHERE media_item_id IN ({$placeholders})")
            ->execute($itemIds);
        $insert = $this->database->prepare("INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source) VALUES (?, ?, 'manual')");
        foreach ($itemIds as $itemId) {
            foreach ($genreIds as $genreId) {
                $insert->execute([$itemId, $genreId]);
            }
        }
    }

    /** @param array<string, mixed>|null $chosen */
    private function closeLookup(int $id, string $status, Identity $identity, ?array $chosen): void
    {
        $statement = $this->database->prepare(
            'UPDATE media_title_lookups
             SET status = :status, source = :source, confidence = 100,
                 external_id = :external_id, external_url = :external_url,
                 matched_title = :matched_title, matched_year = :matched_year,
                 decided_by = :decided_by, decided_at = CURRENT_TIMESTAMP(6)
             WHERE id = :id'
        );
        $statement->execute([
            'status' => $status,
            'source' => 'manual',
            'external_id' => $chosen === null ? null : (string) ($chosen['filmweb_id'] ?? ''),
            'external_url' => $chosen === null ? null : (string) ($chosen['url'] ?? ''),
            'matched_title' => $chosen === null ? null : (string) ($chosen['title'] ?? ''),
            'matched_year' => $chosen === null ? null : ((int) ($chosen['year'] ?? 0) ?: null),
            'decided_by' => $identity->userId,
            'id' => $id,
        ]);
        $this->trail->audit($identity->userId, 'catalog.title_lookup', 'media_title_lookup', (string) $id, ['status' => $status]);
    }
}
