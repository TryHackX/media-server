<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** What plays, in which order, when somebody presses play on a folder. */
final class PlayQueue
{
    public const SHUFFLE_MODES = ['off', 'current', 'all', 'folders', 'mixed'];

    private readonly LibraryFolders $folders;
    private readonly MediaItem $files;

    public function __construct(private readonly PDO $database)
    {
        $this->folders = new LibraryFolders($database);
        $this->files = new MediaItem($database);
    }

    /**
     * A window of a folder's tracks, in the order they play.
     *
     * @param array<string, mixed> $filters
     * @return array{items:array<int, array<string, mixed>>,has_more:bool,offset:int,total:int}
     */
    public function queue(
        Identity $identity,
        string $kind,
        int $directoryId,
        int $offset = 0,
        int $limit = 160,
        ?int $aroundItemId = null,
        string $query = '',
        array $filters = [],
        string $sort = 'path_asc',
        string $shuffleMode = 'off',
        string $shuffleSeed = ''
    ): array {
        LibraryFolders::assertKind($kind);
        if (
            $kind !== 'music' || $limit < 1 || $limit > 1000 || $offset < 0 || $offset > 1000000
            || !in_array($sort, LibraryBrowser::SORTS, true)
            || !in_array($shuffleMode, self::SHUFFLE_MODES, true)
            || ($shuffleMode !== 'off' && preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $shuffleSeed) !== 1)
        ) {
            throw new BridgeRequestException();
        }
        // The whole library, shuffled: whatever was searched for or filtered out.
        $wholeLibrary = $shuffleMode === 'all';
        $directory = $this->folders->scope($kind, $wholeLibrary ? null : $directoryId);
        $query = $wholeLibrary ? '' : LibrarySearch::cleanQuery($query);
        $filters = $wholeLibrary ? [] : LibraryFilters::normalizeFilters($filters);

        $orderBinds = [];
        if ($shuffleMode === 'off') {
            $order = LibraryBrowser::itemOrderSql($sort);
            if ($query === '' && $filters === []) {
                // The other sources stand before the first one's folders.
                if (count($directory['sources']) > 1) {
                    $roots = implode(', ', array_column($directory['sources'], 0));
                    $order = "FIELD(mi.root_id, {$roots}), LOCATE('/', mi.relative_path) = 0,"
                        . " CASE WHEN LOCATE('/', mi.relative_path) = 0 THEN NULL ELSE mi.relative_path END, {$order}";
                } else {
                    $order = 'mi.directory_hash = :own_folder,'
                        . ' CASE WHEN mi.directory_hash = :own_folder_again THEN NULL ELSE mi.relative_path END, ' . $order;
                    $orderBinds = array_fill_keys([':own_folder', ':own_folder_again'], [(string) $directory['path_hash'], PDO::PARAM_LOB]);
                }
            }
        } else {
            $order = $shuffleMode === 'folders'
                ? "CRC32(CONCAT(:queue_seed, '-folder-', HEX(mi.directory_hash))), mi.relative_path, mi.id"
                : "CRC32(CONCAT(:queue_seed, '-item-', mi.id)), mi.id";
            $orderBinds = [':queue_seed' => [$shuffleSeed, PDO::PARAM_STR]];
        }

        $where = [LibraryFolders::sourceSql($directory), "mi.media_kind = 'audio'", 'mi.deleted_at IS NULL', "mi.catalog_status = 'ready'"];
        if (!$wholeLibrary) {
            $where[] = LibrarySearch::subtreeSql();
        }
        if ($query !== '') {
            $where[] = LibrarySearch::itemSearchCondition($query);
        }
        array_push($where, ...LibraryFilters::filterConditions($filters));
        $from = 'FROM media_items mi LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id'
            . ($shuffleMode === 'off' ? LibraryBrowser::itemOrderJoins($sort) : '')
            . ' WHERE ' . implode(' AND ', $where);
        $ask = function (string $sql, bool $ordered, array $numbers = []) use ($directory, $wholeLibrary, $query, $filters, $orderBinds): PDOStatement {
            $statement = $this->database->prepare($sql);
            if (!$wholeLibrary) {
                LibrarySearch::bindSubtree($statement, (string) $directory['relative_path']);
            }
            if ($query !== '') {
                LibrarySearch::bindSearch($statement, $query);
            }
            LibraryFilters::bindFilters($statement, $filters);
            foreach ($ordered ? $orderBinds : [] as $name => [$value, $type]) {
                $statement->bindValue($name, $value, $type);
            }
            foreach ($numbers as $name => $value) {
                $statement->bindValue($name, $value, PDO::PARAM_INT);
            }
            $statement->execute();
            return $statement;
        };

        $total = (int) $ask("SELECT COUNT(*) {$from}", false)->fetchColumn();
        if ($aroundItemId !== null) {
            $place = $ask(
                "SELECT ranked.place
                   FROM (SELECT mi.id, ROW_NUMBER() OVER (ORDER BY {$order}) AS place {$from}) ranked
                  WHERE ranked.id = :around_id",
                true,
                [':around_id' => $aroundItemId]
            )->fetchColumn();
            if ($place !== false) {
                $offset = max(0, min($total - $limit, (int) $place - 1 - intdiv($limit, 3)));
            }
        }
        $ids = array_map('intval', $ask(
            "SELECT mi.id {$from} ORDER BY {$order} LIMIT :row_limit OFFSET :row_offset",
            true,
            [':row_limit' => $limit, ':row_offset' => $offset]
        )->fetchAll(PDO::FETCH_COLUMN));
        $cards = $ids === [] ? [] : $this->files->itemsById($identity, $ids);
        return [
            'items' => array_values(array_map(
                static fn (int $id): array => $cards[$id]['item'],
                array_filter($ids, static fn (int $id): bool => isset($cards[$id]))
            )),
            'has_more' => $offset + count($ids) < $total,
            'offset' => $offset,
            'total' => $total,
        ];
    }
}
