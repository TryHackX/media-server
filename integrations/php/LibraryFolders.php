<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Which folder a request means, which sources stand behind it, and which of their files belong to the library. */
final class LibraryFolders
{
    public function __construct(private readonly PDO $database)
    {
    }

    /** The first files of a folder and of the folders in it, by name. @return list<int> */
    public function folderItemIds(string $kind, int $directoryId, int $limit): array
    {
        self::assertKind($kind);
        if ($limit < 1 || $limit > 1001) {
            throw new BridgeRequestException();
        }
        $directory = $this->scope($kind, $directoryId);
        $statement = $this->database->prepare(
            'SELECT mi.id
             FROM media_items mi
             WHERE ' . self::sourceSql($directory) . "
               AND mi.deleted_at IS NULL
               AND mi.catalog_status = 'ready'
               AND " . LibrarySearch::subtreeSql() . "
             ORDER BY mi.relative_path
             LIMIT :row_limit"
        );
        LibrarySearch::bindSubtree($statement, (string) $directory['relative_path']);
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->execute();
        return array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
    }

    /** Whether pulling this folder means pulling the whole library. */
    public function directoryScope(string $kind, int $directoryId): string
    {
        self::assertKind($kind);
        return (string) $this->directory($kind, $directoryId)['relative_path'] === '' ? 'library' : 'folder';
    }

    /** @return array<string, mixed> */
    public function directory(string $kind, ?int $directoryId): array
    {
        if ($directoryId !== null && $directoryId < 1) {
            throw new BridgeRequestException();
        }
        $where = $directoryId === null ? "md.relative_path = ''" : 'md.id = :directory_id';
        $statement = $this->database->prepare(
            "SELECT md.*, mr.slug AS root_slug, mr.display_name AS root_name, mr.media_kind AS root_kind,
                    pmi.media_kind AS preview_kind
             FROM media_directories md
             INNER JOIN media_roots mr ON mr.id = md.root_id
             LEFT JOIN media_items pmi ON pmi.id = md.preview_media_item_id AND pmi.deleted_at IS NULL
             WHERE {$where}
               AND mr.media_kind IN (:kind, 'mixed')
               AND mr.is_enabled = 1
               AND md.deleted_at IS NULL
             ORDER BY (mr.media_kind = :own_kind) DESC, mr.id
             LIMIT 1"
        );
        if ($directoryId !== null) {
            $statement->bindValue(':directory_id', $directoryId, PDO::PARAM_INT);
        }
        $statement->bindValue(':kind', $kind, PDO::PARAM_STR);
        $statement->bindValue(':own_kind', $kind, PDO::PARAM_STR);
        $statement->execute();
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Folder jest niedostępny.');
        }
        // Which library the folder was opened as: a mixed root holds both kinds
        // of file and shows each library its own.
        $row['library_kind'] = $kind;
        $row['sources'] = [[(int) $row['root_id'], (string) $row['root_kind']]];
        $row['others'] = [];
        return $row;
    }

    /**
     * A folder to list, search, play or pack from.
     *
     * @return array<string, mixed> the folder, with `others` (those sources, as folders) and `sources` (what is in scope)
     */
    public function scope(string $kind, ?int $directoryId): array
    {
        $directory = $this->directory($kind, $directoryId);
        $isTop = (string) $directory['relative_path'] === ''
            && ($directoryId === null || (int) $this->directory($kind, null)['id'] === (int) $directory['id']);
        if ($isTop) {
            $directory['others'] = $this->otherSources($kind, $directory);
            $directory['sources'] = array_map(
                static fn (array $source): array => [(int) $source['root_id'], (string) $source['root_kind']],
                [...$directory['others'], $directory]
            );
        }
        return $directory;
    }

    /**
     * The other sources of this library, as folders of its top level.
     *
     * @param array<string, mixed> $top the library's first source's root folder
     * @return array<int, array<string, mixed>>
     */
    private function otherSources(string $kind, array $top): array
    {
        $statement = $this->database->prepare(
            "SELECT md.*, mr.slug AS root_slug, mr.display_name AS root_name, mr.media_kind AS root_kind,
                    pmi.media_kind AS preview_kind
             FROM media_directories md
             INNER JOIN media_roots mr ON mr.id = md.root_id
             LEFT JOIN media_items pmi ON pmi.id = md.preview_media_item_id AND pmi.deleted_at IS NULL
             WHERE md.relative_path = ''
               AND md.root_id <> :first_root
               AND mr.media_kind IN (:kind, 'mixed')
               AND mr.is_enabled = 1
               AND md.deleted_at IS NULL
             ORDER BY mr.display_name, mr.id"
        );
        $statement->bindValue(':first_root', (int) $top['root_id'], PDO::PARAM_INT);
        $statement->bindValue(':kind', $kind, PDO::PARAM_STR);
        $statement->execute();
        return array_map(
            static fn (array $row): array => $row + ['library_kind' => $kind],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * The files of the sources in scope; of a mixed one those of the library it was opened as, and the pictures and
     * notes beside them.
     *
     * @param array<string, mixed> $directory
     */
    public static function sourceSql(array $directory): string
    {
        $roots = ['whole' => [], 'mixed' => []];
        foreach ($directory['sources'] as [$id, $kind]) {
            $roots[$kind === 'mixed' ? 'mixed' : 'whole'][] = $id;
        }
        $foreign = $directory['library_kind'] === 'music' ? 'video' : 'audio';
        $parts = array_filter([
            $roots['whole'] === [] ? '' : 'mi.root_id IN (' . implode(', ', $roots['whole']) . ')',
            $roots['mixed'] === [] ? '' : '(mi.root_id IN (' . implode(', ', $roots['mixed']) . ") AND mi.media_kind <> '{$foreign}')",
        ]);
        return count($parts) === 1 ? implode('', $parts) : '(' . implode(' OR ', $parts) . ')';
    }

    /** The folders in scope, below the one a search was started in, that a search finds. Binds what subtreeSql() does. */
    public static function foundFoldersSql(array $directory, string $query): string
    {
        return 'md.root_id IN (' . implode(', ', array_column($directory['sources'], 0)) . ')'
            . " AND md.relative_path <> '' AND md.deleted_at IS NULL"
            . ' AND ' . LibrarySearch::subtreeSql('md') . ' AND ' . LibrarySearch::directorySearchCondition($query);
    }

    public static function assertKind(string $kind): void
    {
        if (!in_array($kind, ['music', 'movies'], true)) {
            throw new BridgeRequestException();
        }
    }

    /** The kind a folder's covers and totals are read as: the source's, or for a mixed source the library's. */
    public static function effectiveKind(array $directory): string
    {
        $rootKind = (string) ($directory['root_kind'] ?? 'mixed');
        return $rootKind === 'mixed' && isset($directory['library_kind']) ? (string) $directory['library_kind'] : $rootKind;
    }
}
