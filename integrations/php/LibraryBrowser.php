<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** The library as its page shows it: the folders and the files of one folder, of a search or of a filter, a page at a time. */
final class LibraryBrowser
{
    /** Accepted listing orders. */
    public const SORTS = [
        'path_asc', 'title_asc', 'title_desc', 'plays_desc', 'rating_desc', 'rating_count_desc',
        'size_desc', 'duration_desc', 'duration_asc', 'random',
    ];

    private readonly LibraryFolders $folders;
    private readonly MediaItem $files;

    public function __construct(private readonly PDO $database)
    {
        $this->folders = new LibraryFolders($database);
        $this->files = new MediaItem($database);
    }

    /** @return array<string, mixed> only `state` for a library with nothing to show yet: no source, or its first scan still going */
    public function browse(
        Identity $identity,
        string $kind,
        ?int $directoryId,
        string $query = '',
        int $page = 1,
        int $limit = 48,
        string $sort = 'title_asc',
        string $randomSeed = '',
        array $filters = []
    ): array {
        LibraryFolders::assertKind($kind);
        if ($page < 1 || $page > 10000 || $limit < 1 || $limit > 100) {
            throw new BridgeRequestException();
        }
        $query = LibrarySearch::cleanQuery($query);
        $filters = LibraryFilters::normalizeFilters($filters);
        if (!in_array($sort, self::SORTS, true)) {
            throw new BridgeRequestException();
        }
        // "random" shuffles the folder order with a client-chosen seed, so paging through the same listing stays
        // consistent; files keep the folder's order (an album is still an album).
        if ($sort === 'random' && preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $randomSeed) !== 1) {
            throw new BridgeRequestException();
        }
        try {
            $directory = $this->folders->scope($kind, $directoryId);
        } catch (CatalogItemNotFoundException $missing) {
            if ($directoryId !== null) {
                throw $missing;
            }
            return ['state' => $this->hasSource($kind) ? 'first_scan' : 'no_source'];
        }
        $offset = ($page - 1) * $limit;

        // A filter asks about pictures, which folders do not have: filtering turns
        // the listing into a flat list of matching files from the whole subtree.
        $filtered = $filters !== [];
        $directoryCount = $filtered ? 0 : $this->directoryCount($directory, $query);
        $directories = !$filtered && $offset < $directoryCount
            ? $this->directoriesPage($directory, $query, $offset, $limit + 1, $sort, $randomSeed)
            : [];
        $remaining = max(0, $limit + 1 - count($directories));
        $itemOffset = max(0, $offset - $directoryCount);
        $items = $remaining > 0
            ? $this->items($identity, $directory, $query, $itemOffset, $remaining, $sort, $filters)
            : [];
        $hasMore = count($directories) + count($items) > $limit;
        if ($hasMore) {
            if (count($directories) > $limit) {
                $directories = array_slice($directories, 0, $limit);
                $items = [];
            } else {
                $items = array_slice($items, 0, $limit - count($directories));
            }
        }
        // Counted once, with the first part, and by the database only when there is more than fits in it.
        $found = $page > 1 || ($query === '' && !$filtered) ? null
            : $directoryCount + ($hasMore ? $this->itemCount($directory, $query, $filters) : count($items));
        if ($page === 1 && $query === '' && !$filtered) {
            $directories = array_merge($directory['others'], $directories);
            foreach ($directory['others'] as $source) {
                $directory['descendant_file_count'] += (int) $source['descendant_file_count'];
                $directory['total_size_bytes'] += (int) $source['total_size_bytes'];
            }
        }
        $ratedDirectories = $this->withDirectoryRatings(array_merge([$directory], $directories));
        $previewDirectories = $this->withDirectoryPreviews($ratedDirectories);
        $directory = array_shift($previewDirectories) ?? $directory;
        $directories = $previewDirectories;

        return [
            'directory' => self::publicDirectory($directory),
            'breadcrumbs' => $this->breadcrumbs($directory, $kind),
            'directories' => array_map([self::class, 'publicDirectory'], $directories),
            'items' => MediaItem::withSavedPositions($this->database, $identity, array_map([MediaItem::class, 'publicItem'], $items)),
            'page' => $page,
            'has_more' => $hasMore,
            'query' => $query,
            'filters' => $filters,
            'found' => $found,
        ];
    }

    /**
     * One file, as its card shows it, and the folder it lies in: what a link to a single title opens.
     *
     * @return array{item:array<string, mixed>,directory_id:int|null}
     */
    public function card(Identity $identity, string $kind, int $itemId): array
    {
        LibraryFolders::assertKind($kind);
        $statement = $this->database->prepare(
            "SELECT mi.id
             FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE mi.id = :item_id
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND (mr.media_kind = :kind OR (mr.media_kind = 'mixed' AND mi.media_kind <> :other_kind))"
        );
        $statement->execute([':item_id' => $itemId, ':kind' => $kind, ':other_kind' => $kind === 'music' ? 'video' : 'audio']);
        if ($statement->fetchColumn() === false) {
            throw new CatalogItemNotFoundException('Tej pozycji nie ma już w bibliotece.');
        }
        $card = $this->files->itemsById($identity, [$itemId])[$itemId];
        $card['item'] = MediaItem::withSavedPositions($this->database, $identity, [$card['item']])[0];
        return $card;
    }

    private function hasSource(string $kind): bool
    {
        $statement = $this->database->prepare("SELECT 1 FROM media_roots WHERE is_enabled = 1 AND media_kind IN (:kind, 'mixed') LIMIT 1");
        $statement->execute([':kind' => $kind]);
        return $statement->fetchColumn() !== false;
    }

    /**
     * How many files a filtered listing holds in total.
     *
     * @param array<string, mixed> $directory
     * @param array<string, string|int> $filters
     */
    private function itemCount(array $directory, string $query, array $filters): int
    {
        [$where, $subtree] = LibrarySearch::itemScopeSql($query, $filters);
        $statement = $this->database->prepare(
            'SELECT COUNT(*)
             FROM media_items mi
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE ' . LibraryFolders::sourceSql($directory) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND {$where}"
        );
        LibrarySearch::bindItemScope($statement, $directory, $subtree);
        if ($query !== '') {
            LibrarySearch::bindSearch($statement, $query);
        }
        LibraryFilters::bindFilters($statement, $filters);
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /** The order of the files in a listing, and of the queue started from it. The last key leaves no ties. */
    public static function itemOrderSql(string $sort): string
    {
        $title = 'COALESCE(mo.title, mi.title)';
        return match ($sort) {
            'title_asc' => "{$title}, mi.relative_path, mi.id",
            'title_desc' => "{$title} DESC, mi.relative_path DESC, mi.id DESC",
            'plays_desc' => "COALESCE(mpt.play_count, 0) DESC, {$title}, mi.id",
            'rating_desc' => "COALESCE(ra.avg_rating, 0) DESC, {$title}, mi.id",
            'rating_count_desc' => "COALESCE(ra.rating_count, 0) DESC, {$title}, mi.id",
            'size_desc' => "mi.size_bytes DESC, {$title}, mi.id",
            // Files with no known length go last either way, so an unprobed film
            // never claims to be the shortest in the library.
            'duration_desc' => "mi.duration_ms IS NULL, mi.duration_ms DESC, {$title}, mi.id",
            'duration_asc' => "mi.duration_ms IS NULL, mi.duration_ms ASC, {$title}, mi.id",
            // As the files lie in the folder: an album in its own order. A shuffle of folders leaves files so too.
            default => 'mi.relative_path, mi.id',
        };
    }

    /** What {@see itemOrderSql()} reads beyond the file and its corrections. */
    public static function itemOrderJoins(string $sort): string
    {
        return match ($sort) {
            'plays_desc' => ' LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id',
            'rating_desc', 'rating_count_desc' => ' LEFT JOIN ' . LibraryRules::RATINGS_SQL . ' ra ON ra.media_item_id = mi.id',
            default => '',
        };
    }

    /** @param array<string, mixed> $directory */
    private static function foldersSql(array $directory, string $query): string
    {
        return $query !== ''
            ? LibraryFolders::foundFoldersSql($directory, $query)
            : 'md.root_id = ' . (int) $directory['root_id'] . ' AND md.parent_path_hash = :parent_hash AND md.deleted_at IS NULL';
    }

    /** @param array<string, mixed> $directory */
    private static function bindFolders(PDOStatement $statement, array $directory, string $query): void
    {
        if ($query === '') {
            $statement->bindValue(':parent_hash', (string) $directory['path_hash'], PDO::PARAM_LOB);
            return;
        }
        LibrarySearch::bindSubtree($statement, (string) $directory['relative_path']);
        LibrarySearch::bindSearch($statement, $query);
    }

    /** @param array<string, mixed> $directory */
    private function directoryCount(array $directory, string $query): int
    {
        $statement = $this->database->prepare('SELECT COUNT(*) FROM media_directories md WHERE ' . self::foldersSql($directory, $query));
        self::bindFolders($statement, $directory, $query);
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /** @param array<string, mixed> $directory
     * @return array<int, array<string, mixed>>
     */
    private function directoriesPage(
        array $directory,
        string $query,
        int $offset,
        int $limit,
        string $sort,
        string $randomSeed = ''
    ): array {
        if ($limit < 1) {
            return [];
        }
        // A folder's rating and plays are those of everything below it.
        $byTotals = in_array($sort, ['rating_desc', 'rating_count_desc', 'plays_desc'], true);
        // "Cafe" and "Café" are equal to the collation: without the rest of the key their order, and with
        // it what lands on which page, would be the server's choice.
        $byName = 'md.name, md.name COLLATE utf8mb4_bin, md.relative_path, md.id';
        $order = match ($sort) {
            'random' => "CRC32(CONCAT(:random_seed, '-dir-', md.id)), md.id",
            'title_desc' => 'md.name DESC, md.name COLLATE utf8mb4_bin DESC, md.relative_path DESC, md.id DESC',
            'size_desc' => "md.total_size_bytes DESC, {$byName}",
            // A folder nobody rated or played has no row here: NULL, last.
            'rating_desc' => "totals.amount / NULLIF(totals.entries, 0) DESC, {$byName}",
            'rating_count_desc' => "COALESCE(totals.entries, 0) DESC, {$byName}",
            'plays_desc' => "totals.amount DESC, {$byName}",
            default => $byName,
        };
        $statement = $this->database->prepare(
            ($byTotals ? self::folderTotalsSql([$directory, ...$directory['others']], $sort === 'plays_desc') : '') .
            "SELECT md.*, mr.slug AS root_slug, mr.display_name AS root_name, mr.media_kind AS root_kind,
                    pmi.media_kind AS preview_kind
             FROM media_directories md
             INNER JOIN media_roots mr ON mr.id = md.root_id
             LEFT JOIN media_items pmi ON pmi.id = md.preview_media_item_id AND pmi.deleted_at IS NULL
             " . ($byTotals ? 'LEFT JOIN folder_totals totals ON totals.path_hash = md.path_hash' : '') . '
             WHERE ' . self::foldersSql($directory, $query) . "
             ORDER BY {$order}
             LIMIT :row_limit OFFSET :row_offset"
        );
        self::bindFolders($statement, $directory, $query);
        if ($sort === 'random') {
            $statement->bindValue(':random_seed', $randomSeed, PDO::PARAM_STR);
        }
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', $offset, PDO::PARAM_INT);
        $statement->execute();
        return $statement->fetchAll(PDO::FETCH_ASSOC);
    }

    /**
     * Which files a folder's rating and plays are counted over: what the library is about — tracks under a music root,
     * films under a film root, both under a mixed one.
     */
    private static function libraryKindSql(string $rootKind, string $alias = 'mi'): string
    {
        return match ($rootKind) {
            'music' => "{$alias}.media_kind = 'audio'",
            'movies' => "{$alias}.media_kind = 'video'",
            default => "{$alias}.media_kind IN ('audio', 'video')",
        };
    }

    /**
     * `WITH … folder_totals (path_hash, amount, entries)`: for every folder of the given folders' sources that has any,
     * the ratings (sum and count) or the plays (sum) of the files in it and in every folder below it.
     *
     * @param array<int, array<string, mixed>> $directories folders of one library
     */
    private static function folderTotalsSql(array $directories, bool $plays): string
    {
        $kinds = self::libraryKindSql(LibraryFolders::effectiveKind($directories[array_key_first($directories)]));
        $roots = implode(', ', array_unique(array_map(static fn (array $directory): int => (int) $directory['root_id'], $directories)));
        $facts = $plays
            ? "SELECT mi.root_id, mi.directory_hash AS path_hash,
                      SUM(mpt.play_count) AS amount, COUNT(*) AS entries
                 FROM media_play_totals mpt
                 INNER JOIN media_items mi ON mi.id = mpt.media_item_id"
            : "SELECT mi.root_id, mi.directory_hash AS path_hash,
                      SUM(ur.rating) AS amount, COUNT(ur.rating) AS entries
                 FROM user_ratings ur
                 INNER JOIN media_items mi ON mi.id = ur.media_item_id AND ur.rating IS NOT NULL";
        return "WITH RECURSIVE folder_direct AS (
                  {$facts}
                  WHERE mi.root_id IN ({$roots})
                    AND mi.deleted_at IS NULL
                    AND mi.catalog_status = 'ready'
                    AND mi.directory_hash IS NOT NULL
                    AND {$kinds}
                  GROUP BY mi.root_id, mi.directory_hash
                ),
                folder_climb (root_id, path_hash, amount, entries, steps) AS (
                  SELECT root_id, path_hash, amount, entries, 0 FROM folder_direct
                  UNION ALL
                  SELECT climb.root_id, parent.parent_path_hash, climb.amount, climb.entries, climb.steps + 1
                    FROM folder_climb climb
                    INNER JOIN media_directories parent
                            ON parent.root_id = climb.root_id AND parent.path_hash = climb.path_hash
                   WHERE parent.parent_path_hash IS NOT NULL AND climb.steps < 64
                ),
                folder_totals AS (
                  SELECT path_hash, SUM(amount) AS amount, SUM(entries) AS entries
                    FROM folder_climb
                   GROUP BY path_hash
                )
                ";
    }

    /** @param array<int, array<string, mixed>> $directories
     * @return array<int, array<string, mixed>>
     */
    private function withDirectoryPreviews(array $directories): array
    {
        if ($directories === []) {
            return [];
        }
        $selects = [];
        foreach ($directories as $index => $directory) {
            $kindFilter = LibraryFolders::effectiveKind($directory) === 'music'
                ? "mi.media_kind = 'audio'"
                : "mi.media_kind IN ('image', 'video')";
            $kindOrder = LibraryFolders::effectiveKind($directory) === 'movies'
                ? "CASE WHEN mi.media_kind <> 'image' THEN 2 WHEN LOWER(SUBSTRING_INDEX(mi.relative_path, '/', -1)) RLIKE '^(poster|folder|cover|plakat|okładka)' THEN 0 ELSE 1 END,"
                : '';
            $selects[] =
                "(SELECT :candidate_directory_{$index} AS directory_id,
                         mi.id AS media_item_id,
                         mi.media_kind
                  FROM media_items mi
                  WHERE mi.root_id = :candidate_root_{$index}
                    AND {$kindFilter}
                    AND mi.deleted_at IS NULL
                    AND mi.catalog_status = 'ready'
                    AND " . LibrarySearch::subtreeSql('mi', "_candidate_{$index}") . "
                  ORDER BY {$kindOrder} mi.id
                  LIMIT 16)";
        }
        $statement = $this->database->prepare(implode(' UNION ALL ', $selects));
        foreach ($directories as $index => $directory) {
            $statement->bindValue(":candidate_directory_{$index}", (int) $directory['id'], PDO::PARAM_INT);
            $statement->bindValue(":candidate_root_{$index}", (int) $directory['root_id'], PDO::PARAM_INT);
            LibrarySearch::bindSubtree($statement, (string) $directory['relative_path'], "_candidate_{$index}");
        }
        $statement->execute();
        $candidates = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $directoryId = (int) $row['directory_id'];
            $candidates[$directoryId][] = [
                'id' => (int) $row['media_item_id'],
                'kind' => (string) $row['media_kind'],
            ];
        }
        foreach ($directories as &$directory) {
            $directoryId = (int) $directory['id'];
            $directory['preview_candidates'] = $candidates[$directoryId] ?? [];
            $fallbackId = $directory['preview_media_item_id'] === null
                ? null
                : (int) $directory['preview_media_item_id'];
            $fallbackKind = is_string($directory['preview_kind'] ?? null)
                ? $directory['preview_kind']
                : null;
            if ($fallbackId !== null && $fallbackKind !== null) {
                $known = array_column($directory['preview_candidates'], 'id');
                if (!in_array($fallbackId, $known, true)) {
                    $directory['preview_candidates'][] = ['id' => $fallbackId, 'kind' => $fallbackKind];
                }
            }
        }
        unset($directory);
        return $directories;
    }

    private function withDirectoryRatings(array $directories): array
    {
        if ($directories === []) {
            return [];
        }
        // The same totals the "by rating" order reads, so a card and its place
        // in the order can never disagree.
        $statement = $this->database->query(self::folderTotalsSql($directories, false) . 'SELECT path_hash, amount, entries FROM folder_totals');
        $ratings = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $entries = (int) $row['entries'];
            $ratings[(string) $row['path_hash']] = [
                'avg_rating' => $entries > 0 ? round((float) $row['amount'] / $entries, 1) : 0.0,
                'rating_count' => $entries,
            ];
        }
        foreach ($directories as &$directory) {
            $rating = $ratings[(string) $directory['path_hash']] ?? ['avg_rating' => 0.0, 'rating_count' => 0];
            $directory['avg_rating'] = $rating['avg_rating'];
            $directory['rating_count'] = $rating['rating_count'];
        }
        unset($directory);
        return $directories;
    }

    /** @param array<string, mixed> $directory
     * @return array<int, array<string, mixed>>
     */
    private function items(
        Identity $identity,
        array $directory,
        string $query,
        int $offset,
        int $limit,
        string $sort,
        array $filters = []
    ): array {
        [$where, $subtree] = LibrarySearch::itemScopeSql($query, $filters);
        $kindOrder = LibraryFolders::effectiveKind($directory) === 'movies'
            ? "CASE mi.media_kind WHEN 'video' THEN 0 WHEN 'image' THEN 1 WHEN 'audio' THEN 2 ELSE 3 END"
            : "CASE mi.media_kind WHEN 'audio' THEN 0 WHEN 'video' THEN 1 WHEN 'image' THEN 2 ELSE 3 END";
        $itemOrder = self::itemOrderSql($sort);
        $statement = $this->database->prepare(
            MediaItem::itemSelect() . '
              WHERE ' . LibraryFolders::sourceSql($directory) . "
                AND mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'
                AND {$where}
              ORDER BY {$kindOrder}, {$itemOrder}
              LIMIT :row_limit OFFSET :row_offset"
        );
        Input::bindIdentity($statement, $identity);
        LibrarySearch::bindItemScope($statement, $directory, $subtree);
        if ($query !== '') {
            LibrarySearch::bindSearch($statement, $query);
        }
        LibraryFilters::bindFilters($statement, $filters);
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', $offset, PDO::PARAM_INT);
        $statement->execute();
        return $statement->fetchAll(PDO::FETCH_ASSOC);
    }

    /**
     * The way to a folder from the top of its library, which a source of its own is a step below.
     *
     * @param array<string, mixed> $directory
     * @return array<int, array<string, int|string>>
     */
    private function breadcrumbs(array $directory, string $kind): array
    {
        $rows = [];
        $current = $directory;
        for ($guard = 0; $guard < 64; $guard++) {
            $rows[] = [
                'id' => (int) $current['id'],
                'name' => (string) (($current['relative_path'] ?? '') === '' ? $current['root_name'] : $current['name']),
            ];
            if ($current['parent_path_hash'] === null) {
                break;
            }
            $statement = $this->database->prepare(
                'SELECT md.*, mr.display_name AS root_name
                 FROM media_directories md
                 INNER JOIN media_roots mr ON mr.id = md.root_id
                 WHERE md.root_id = :root_id AND md.path_hash = :path_hash AND md.deleted_at IS NULL
                 LIMIT 1'
            );
            $statement->bindValue(':root_id', (int) $current['root_id'], PDO::PARAM_INT);
            $statement->bindValue(':path_hash', (string) $current['parent_path_hash'], PDO::PARAM_LOB);
            $statement->execute();
            $parent = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($parent)) {
                break;
            }
            $current = $parent;
        }
        $top = $this->folders->directory($kind, null);
        if ((int) $top['root_id'] !== (int) $directory['root_id']) {
            $rows[] = ['id' => (int) $top['id'], 'name' => (string) $top['root_name']];
        }
        return array_reverse($rows);
    }

    /** @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private static function publicDirectory(array $row): array
    {
        return [
            'id' => (int) $row['id'],
            'name' => (string) (($row['relative_path'] ?? '') === '' ? ($row['root_name'] ?? $row['name']) : $row['name']),
            'relative_path' => (string) $row['relative_path'],
            'direct_file_count' => (int) $row['direct_file_count'],
            'descendant_file_count' => (int) $row['descendant_file_count'],
            'total_size_bytes' => (int) $row['total_size_bytes'],
            'preview_media_item_id' => $row['preview_media_item_id'] === null ? null : (int) $row['preview_media_item_id'],
            'preview_kind' => is_string($row['preview_kind'] ?? null) ? $row['preview_kind'] : null,
            'preview_candidates' => is_array($row['preview_candidates'] ?? null) ? $row['preview_candidates'] : [],
            'avg_rating' => round((float) ($row['avg_rating'] ?? 0), 1),
            'rating_count' => (int) ($row['rating_count'] ?? 0),
        ];
    }
}
