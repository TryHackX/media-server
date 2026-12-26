<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** Which files go into an archive of a folder or of what was found. */
final class ArchiveSelection
{
    private readonly LibraryFolders $folders;

    public function __construct(private readonly PDO $database)
    {
        $this->folders = new LibraryFolders($database);
    }

    /** @return list<int> */
    public function archiveItemIds(string $kind, int $directoryId, int $maximum = 1000): array
    {
        return self::archived($this->folders->folderItemIds($kind, $directoryId, $maximum + 1), $maximum);
    }

    /**
     * What a searched or filtered listing holds, for a ZIP.
     *
     * @param array<string, mixed> $filters
     * @return array<int, int>
     */
    public function archiveSearchItemIds(
        string $kind,
        int $directoryId,
        string $query,
        array $filters = [],
        int $maximum = 1000
    ): array {
        LibraryFolders::assertKind($kind);
        $query = LibrarySearch::cleanQuery($query);
        $filters = LibraryFilters::normalizeFilters($filters);
        if (($query === '' && $filters === []) || $maximum < 1 || $maximum > 1000) {
            throw new BridgeRequestException();
        }
        $directory = $this->folders->scope($kind, $directoryId);
        if ($filters !== []) {
            return $this->filteredItemIds($directory, $query, $filters, $maximum);
        }
        $prefix = (string) $directory['relative_path'];
        $sources = LibraryFolders::sourceSql($directory);
        // What a search shows is files that match and folders that match, and a folder that matches brings everything
        // under it.
        $found = [];
        $collect = function (\PDOStatement $statement) use (&$found, $maximum): void {
            $statement->execute();
            foreach ($statement->fetchAll(PDO::FETCH_COLUMN) as $id) {
                $found[(int) $id] = true;
            }
            if (count($found) > $maximum) {
                self::archived(array_keys($found), $maximum);
            }
        };

        $own = $this->database->prepare(
            "SELECT mi.id
             FROM media_items mi
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE {$sources}
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND " . LibrarySearch::subtreeSql() . "
               AND " . LibrarySearch::itemSearchCondition($query) . "
             ORDER BY mi.id
             LIMIT :row_limit"
        );
        LibrarySearch::bindSubtree($own, $prefix);
        LibrarySearch::bindSearch($own, $query);
        $own->bindValue(':row_limit', $maximum + 1, PDO::PARAM_INT);
        $collect($own);

        $folders = $this->database->prepare(
            'SELECT md.root_id, md.relative_path
             FROM media_directories md
             WHERE ' . LibraryFolders::foundFoldersSql($directory, $query) . '
             ORDER BY md.root_id, md.relative_path'
        );
        LibrarySearch::bindSubtree($folders, $prefix);
        LibrarySearch::bindSearch($folders, $query);
        $folders->execute();
        // A matching folder inside a matching folder adds nothing the outer one
        // has not brought already, so only the outermost are read.
        $outermost = [];
        foreach ($folders->fetchAll(PDO::FETCH_ASSOC) as $folder) {
            $path = (string) $folder['relative_path'];
            $covered = false;
            foreach ($outermost as $kept) {
                if ((int) $kept['root_id'] === (int) $folder['root_id'] && str_starts_with($path, $kept['relative_path'] . '/')) {
                    $covered = true;
                    break;
                }
            }
            if (!$covered) {
                $outermost[] = $folder;
            }
        }
        foreach (array_chunk($outermost, 40) as $chunk) {
            $ranges = [];
            foreach ($chunk as $index => $folder) {
                $ranges[] = 'mi.root_id = ' . (int) $folder['root_id'] . ' AND ' . LibrarySearch::subtreeSql('mi', "_folder_{$index}");
            }
            $under = $this->database->prepare(
                "SELECT mi.id
                 FROM media_items mi
                 WHERE {$sources}
                   AND mi.deleted_at IS NULL
                   AND mi.catalog_status = 'ready'
                   AND (" . implode(' OR ', $ranges) . ")
                 ORDER BY mi.id
                 LIMIT :row_limit"
            );
            foreach ($chunk as $index => $folder) {
                LibrarySearch::bindSubtree($under, (string) $folder['relative_path'], "_folder_{$index}");
            }
            $under->bindValue(':row_limit', $maximum + 1, PDO::PARAM_INT);
            $collect($under);
        }

        $ids = self::archived(array_keys($found), $maximum);
        sort($ids, SORT_NUMERIC);
        return $ids;
    }

    /**
     * The files of a filtered listing, which shows no folders: exactly those, wherever under the folder they lie.
     *
     * @param array<string, mixed> $directory
     * @param array<string, string|int> $filters
     * @return array<int, int>
     */
    private function filteredItemIds(array $directory, string $query, array $filters, int $maximum): array
    {
        [$where, $subtree] = LibrarySearch::itemScopeSql($query, $filters);
        $statement = $this->database->prepare(
            'SELECT mi.id
             FROM media_items mi
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE ' . LibraryFolders::sourceSql($directory) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND {$where}
             ORDER BY mi.relative_path
             LIMIT :row_limit"
        );
        LibrarySearch::bindItemScope($statement, $directory, $subtree);
        if ($query !== '') {
            LibrarySearch::bindSearch($statement, $query);
        }
        LibraryFilters::bindFilters($statement, $filters);
        $statement->bindValue(':row_limit', $maximum + 1, PDO::PARAM_INT);
        $statement->execute();
        return self::archived($statement->fetchAll(PDO::FETCH_COLUMN), $maximum);
    }

    /**
     * @param array<int, int|string> $found one more than `$maximum` when there are too many
     * @return list<int>
     */
    public static function archived(array $found, int $maximum): array
    {
        if ($found === []) {
            throw new BridgeRequestException('Nie ma tu plików do pobrania.');
        }
        if (count($found) > $maximum) {
            throw new BridgeRequestException('Jedno archiwum mieści najwyżej 1000 plików. Pobierz mniejszą część.');
        }
        return array_map('intval', array_values($found));
    }
}
