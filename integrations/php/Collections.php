<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Playlists: made by hand or by rules, shared, rated, read page by page. */
final class Collections
{
    /** Orders a playlist (collection) can be read in. */
    public const COLLECTION_SORTS = [
        'position', 'title_asc', 'title_desc', 'own_rating_desc',
        'rating_desc', 'plays_desc', 'added_desc', 'random',
    ];
    /** How many tracks a playlist card may draw its fallback cover from. */
    private const PREVIEW_CANDIDATES = 16;
    private const COLLECTION_NAME_TAKEN = 'Masz już playlistę o tej nazwie. Wybierz inną nazwę.';

    private readonly Access $access;
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
        $this->trail = new AuditLog($database);
    }

    /** @return array<int, array<string, mixed>> */
    public function collections(
        Identity $identity,
        ?string $kind = null,
        string $owner = 'mine',
        string $visibility = 'all',
        bool $enforcePermission = true,
        string $sort = 'updated_desc',
        ?int $ownerId = null,
        bool $namesOnly = false
    ): array
    {
        if ($kind !== null && !in_array($kind, ['music', 'movies'], true)) {
            throw new BridgeRequestException();
        }
        // A group without one library sees only the other library's collections.
        $kind = $this->access->narrowLibraryKind($identity, $kind);
        if ($kind === '') {
            return [];
        }
        if (!in_array($owner, ['mine', 'others', 'all'], true)
            || !in_array($visibility, ['private', 'public', 'all'], true)) {
            throw new BridgeRequestException();
        }
        if (!in_array($sort, ['updated_desc', 'name_asc', 'name_desc', 'rating_desc', 'plays_desc', 'items_desc'], true)) {
            throw new BridgeRequestException();
        }
        if ($enforcePermission && $owner !== 'mine') {
            $this->access->assertPermission($identity, 'can_browse_collections');
        }
        $where = ['(uc.user_id = :access_user OR uc.is_shared = 1)'];
        $params = ['access_user' => $identity->userId];
        if ($owner === 'mine') {
            $where[] = 'uc.user_id = :mine_user';
            $params['mine_user'] = $identity->userId;
        } elseif ($owner === 'others') {
            $where[] = 'uc.user_id <> :others_user';
            $where[] = 'uc.is_shared = 1';
            $params['others_user'] = $identity->userId;
        }
        if ($ownerId !== null) {
            $where[] = 'uc.user_id = :owner_id';
            $params['owner_id'] = $ownerId;
        }
        if ($visibility === 'private') {
            $where[] = 'uc.user_id = :private_user';
            $where[] = 'uc.is_shared = 0';
            $params['private_user'] = $identity->userId;
        } elseif ($visibility === 'public') {
            $where[] = 'uc.is_shared = 1';
        }
        $sql =
            'SELECT uc.id, uc.user_id, u.username AS owner_name, uc.name, uc.description, uc.media_kind, uc.rules_json,
                    uc.is_shared, uc.queue_rating, uc.queue_favorite, uc.created_at, uc.updated_at,
                    COUNT(uci.media_item_id) AS item_count
             FROM user_collections uc
             INNER JOIN users u ON u.id = uc.user_id
             LEFT JOIN user_collection_items uci ON uci.collection_id = uc.id
             WHERE ' . implode(' AND ', $where);
        if ($kind !== null) {
            $sql .= ' AND uc.media_kind = :media_kind';
            $params['media_kind'] = $kind;
        }
        $sql .= ' GROUP BY uc.id, u.username ORDER BY uc.updated_at DESC, uc.name';
        $statement = $this->database->prepare($sql);
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
        $statement->execute();
        $collections = array_map(static function (array $row) use ($identity): array {
            $rules = $row['rules_json'] === null ? null : json_decode((string) $row['rules_json'], true);
            return [
                'id' => (int) $row['id'],
                'owner_id' => (int) $row['user_id'],
                'owner_name' => (string) $row['owner_name'],
                'is_owned' => (int) $row['user_id'] === $identity->userId,
                'name' => (string) $row['name'],
                'description' => (string) ($row['description'] ?? ''),
                'media_kind' => (string) $row['media_kind'],
                'is_smart' => is_array($rules),
                'rules' => is_array($rules) ? $rules : null,
                'is_shared' => (int) ($row['is_shared'] ?? 0) === 1,
                // How this list wants its queue drawn; 'inherit' defers to the
                // account reading it, which is what every list starts out as.
                'queue_rating' => (string) ($row['queue_rating'] ?? 'inherit'),
                'queue_favorite' => (string) ($row['queue_favorite'] ?? 'inherit'),
                // A smart list has no items of its own: how many it finds is counted below.
                'item_count' => is_array($rules) ? null : (int) $row['item_count'],
                // Two different facts, and the names say which is which: the
                // list's own stars, and the average of the stars its tracks got.
                'rating' => null,
                'avg_rating' => 0.0,
                'rating_count' => 0,
                'items_avg_rating' => 0.0,
                'items_rating_count' => 0,
                'total_play_count' => 0,
                'has_artwork' => false,
                'artwork_revision' => '',
                'preview_candidates' => [],
                'created_at' => (string) $row['created_at'],
                'updated_at' => (string) $row['updated_at'],
            ];
        }, $statement->fetchAll(PDO::FETCH_ASSOC));
        // Counting what a smart list finds reads the whole library, so a page
        // that needs the names first asks for just them.
        if ($namesOnly) {
            return $collections;
        }
        // Manual lists share one shape, so their statistics and cover candidates come from a single grouped query
        // instead of one query per list.
        $manualIds = array_values(array_map(
            static fn (array $row): int => (int) $row['id'],
            array_filter($collections, static fn (array $row): bool => $row['is_smart'] !== true)
        ));
        $batched = $this->manualCollectionStatistics($manualIds);
        $artwork = $this->collectionsWithArtwork(array_map(
            static fn (array $row): int => (int) $row['id'],
            $collections
        ));
        $manualCandidates = $this->manualCollectionPreviewCandidates(
            array_values(array_filter($manualIds, static fn (int $id): bool => !isset($artwork[$id])))
        );
        $votes = $this->collectionRatings($identity->userId, array_map(
            static fn (array $row): int => (int) $row['id'],
            $collections
        ));
        foreach ($collections as &$collection) {
            $id = (int) $collection['id'];
            $statistics = $collection['is_smart'] === true
                ? $this->collectionStatistics($identity, $collection)
                : ($batched[$id] ?? self::emptyCollectionStatistics());
            $collection = array_merge($collection, $statistics);
            $vote = $votes[$id] ?? null;
            $collection['rating'] = $vote['user_rating'] ?? null;
            $collection['avg_rating'] = $vote['avg_rating'] ?? 0.0;
            $collection['rating_count'] = $vote['rating_count'] ?? 0;
            $collection['has_artwork'] = isset($artwork[$id]);
            $collection['artwork_revision'] = $artwork[$id] ?? '';
            // A card without an own cover borrows one from its contents, so the
            // candidates are only worth fetching when there is no own cover.
            if (!$collection['has_artwork']) {
                $collection['preview_candidates'] = $collection['is_smart'] === true
                    ? $this->collectionPreviewCandidates($identity, $collection, $collection['rules'])
                    : ($manualCandidates[$id] ?? []);
            }
        }
        unset($collection);
        usort($collections, static function (array $left, array $right) use ($sort): int {
            $result = match ($sort) {
                'name_asc' => strnatcmp(self::nameKey($left['name']), self::nameKey($right['name'])),
                'name_desc' => strnatcmp(self::nameKey($right['name']), self::nameKey($left['name'])),
                // "Best rated" means the list people rated best, not the list whose songs happen to be well rated —
                // that is what the stars on its card say, and a sort must agree with what it sorts.
                'rating_desc' => ((float) $right['avg_rating'] <=> (float) $left['avg_rating'])
                    ?: ((int) $right['rating_count'] <=> (int) $left['rating_count']),
                'plays_desc' => ((int) $right['total_play_count'] <=> (int) $left['total_play_count']),
                'items_desc' => ((int) $right['item_count'] <=> (int) $left['item_count']),
                default => strcmp((string) $right['updated_at'], (string) $left['updated_at']),
            };
            return $result !== 0 ? $result : ((int) $left['id'] <=> (int) $right['id']);
        });
        return $collections;
    }

    /** @param array<string, mixed> $payload */
    public function createCollection(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $name = Input::optionalText($payload['name'] ?? null, 191);
        if ($name === null || mb_strlen($name) < 2) {
            throw new BridgeRequestException('Nazwa kolekcji musi mieć co najmniej 2 znaki.');
        }
        $kind = $payload['media_kind'] ?? null;
        if (!is_string($kind) || !in_array($kind, ['music', 'movies'], true)) {
            throw new BridgeRequestException();
        }
        $this->access->assertLibraryAccess($identity, $kind);
        $rules = CollectionRules::collectionRules($payload['rules'] ?? null);
        $description = Input::optionalText($payload['description'] ?? null, 500) ?? '';
        $queueRating = CollectionRules::queueRatingMode($payload['queue_rating'] ?? null);
        $queueFavorite = CollectionRules::queueFavoriteMode($payload['queue_favorite'] ?? null);
        $this->assertCollectionNameFree($identity->userId, $kind, $name, null);
        $statement = $this->database->prepare(
            'INSERT INTO user_collections
                (user_id, name, description, media_kind, rules_json, is_shared, queue_rating, queue_favorite)
             VALUES (:user_id, :name, :description, :media_kind, :rules_json, 0, :queue_rating, :queue_favorite)'
        );
        try {
            $statement->execute([
                'user_id' => $identity->userId,
                'name' => $name,
                'description' => $description,
                'media_kind' => $kind,
                'rules_json' => $rules === null ? null : json_encode($rules, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
                'queue_rating' => $queueRating,
                'queue_favorite' => $queueFavorite,
            ]);
        } catch (\PDOException $error) {
            throw self::collectionNameTaken($error);
        }
        $id = (int) $this->database->lastInsertId();
        $this->trail->audit($identity->userId, 'collection.create', 'collection', (string) $id, [
            'name' => $name, 'media_kind' => $kind, 'smart' => $rules !== null,
        ]);
        return ['success' => true, 'id' => $id];
    }

    /**
     * Change an owned collection: its name, description, rules, and how its queue is drawn.
     *
     * @param array<string, mixed> $payload
     */
    public function updateCollection(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $id = Input::positiveId($payload['collection_id'] ?? null);
        $owned = $this->ownedCollection($identity, $id);
        $assignments = [];
        $params = ['id' => $id, 'user_id' => $identity->userId];
        $changes = [];
        if (array_key_exists('name', $payload)) {
            $name = Input::optionalText($payload['name'], 191);
            if ($name === null || mb_strlen($name) < 2) {
                throw new BridgeRequestException('Nazwa kolekcji musi mieć co najmniej 2 znaki.');
            }
            $this->assertCollectionNameFree($identity->userId, (string) $owned['media_kind'], $name, $id);
            $assignments[] = 'name = :name';
            $params['name'] = $name;
            $changes['name'] = $name;
        }
        if (array_key_exists('description', $payload)) {
            $description = Input::optionalText($payload['description'], 500) ?? '';
            $assignments[] = 'description = :description';
            $params['description'] = $description;
            $changes['description'] = $description;
        }
        // Display settings for the queue this list builds.
        if (array_key_exists('queue_rating', $payload)) {
            $queueRating = CollectionRules::queueRatingMode($payload['queue_rating']);
            $assignments[] = 'queue_rating = :queue_rating';
            $params['queue_rating'] = $queueRating;
            $changes['queue_rating'] = $queueRating;
        }
        if (array_key_exists('queue_favorite', $payload)) {
            $queueFavorite = CollectionRules::queueFavoriteMode($payload['queue_favorite']);
            $assignments[] = 'queue_favorite = :queue_favorite';
            $params['queue_favorite'] = $queueFavorite;
            $changes['queue_favorite'] = $queueFavorite;
        }
        // A list keeps its kind: rules would hide what was put on it by hand.
        if (array_key_exists('rules', $payload)) {
            $rules = CollectionRules::collectionRules($payload['rules']);
            if ($rules === null || $owned['rules_json'] === null) {
                throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
            }
            $assignments[] = 'rules_json = :rules_json';
            $params['rules_json'] = json_encode($rules, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE);
            $changes['rules'] = true;
        }
        if ($assignments === []) {
            throw new BridgeRequestException('Brak zmian do zapisania.');
        }
        try {
            $this->database->prepare(
                'UPDATE user_collections SET ' . implode(', ', $assignments) . ', updated_at = CURRENT_TIMESTAMP(6)
                 WHERE id = :id AND user_id = :user_id'
            )->execute($params);
        } catch (\PDOException $error) {
            throw self::collectionNameTaken($error);
        }
        $this->trail->audit($identity->userId, 'collection.update', 'collection', (string) $id, $changes);
        return ['success' => true];
    }

    /** One name per account and library (uq_user_collections_name). */
    private function assertCollectionNameFree(int $userId, string $mediaKind, string $name, ?int $exceptId): void
    {
        $statement = $this->database->prepare(
            'SELECT id FROM user_collections
              WHERE user_id = :user_id AND media_kind = :media_kind AND name = :name LIMIT 1'
        );
        $statement->execute(['user_id' => $userId, 'media_kind' => $mediaKind, 'name' => $name]);
        $found = $statement->fetchColumn();
        if ($found !== false && (int) $found !== $exceptId) {
            throw new BridgeRequestException(self::COLLECTION_NAME_TAKEN);
        }
    }

    /** Two requests at once can both pass the question above; the key then answers, and says the same. */
    private static function collectionNameTaken(\PDOException $error): \Throwable
    {
        return (int) ($error->errorInfo[1] ?? 0) === 1062
            ? new BridgeRequestException(self::COLLECTION_NAME_TAKEN)
            : $error;
    }

    /**
     * Swap one item with its position-neighbour in an owned manual collection.
     *
     * @param array<string, mixed> $payload
     */
    public function moveCollectionItem(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $id = Input::positiveId($payload['collection_id'] ?? null);
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $direction = $payload['direction'] ?? null;
        if (!in_array($direction, ['up', 'down'], true)) {
            throw new BridgeRequestException();
        }
        $this->database->beginTransaction();
        try {
            $library = $this->lockedManualCollection($identity, $id);
            $current = $this->database->prepare(
                'SELECT position FROM user_collection_items
                 WHERE collection_id = :collection_id AND media_item_id = :item_id'
            );
            $current->execute(['collection_id' => $id, 'item_id' => $itemId]);
            $position = $current->fetchColumn();
            if ($position === false) {
                throw new CatalogItemNotFoundException('Pozycja nie istnieje w kolekcji.');
            }
            $position = (int) $position;
            // The item next to it on the list as it is shown: one whose file is away keeps its place
            // and is not on it, and changing places with that one changed nothing to be seen.
            [$beyond, $nearest] = $direction === 'up' ? ['<', 'DESC'] : ['>', 'ASC'];
            $neighbour = $this->database->prepare(
                "SELECT uci.media_item_id, uci.position
                   FROM user_collection_items uci
                   INNER JOIN media_items mi ON mi.id = uci.media_item_id
                   INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                  WHERE uci.collection_id = :collection_id AND uci.position {$beyond} :position
                    AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND " . LibraryRules::filesSql($library) . "
                  ORDER BY uci.position {$nearest}, uci.media_item_id {$nearest} LIMIT 1"
            );
            $neighbour->execute(['collection_id' => $id, 'position' => $position]);
            $other = $neighbour->fetch(PDO::FETCH_ASSOC);
            if (is_array($other)) {
                $swap = $this->database->prepare(
                    'UPDATE user_collection_items SET position = :position
                     WHERE collection_id = :collection_id AND media_item_id = :item_id'
                );
                $swap->execute(['position' => (int) $other['position'], 'collection_id' => $id, 'item_id' => $itemId]);
                $swap->execute(['position' => $position, 'collection_id' => $id, 'item_id' => (int) $other['media_item_id']]);
                $this->touchCollection($id);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'neighbour_id' => is_array($other) ? (int) $other['media_item_id'] : null];
    }

    /**
     * One of the caller's own hand-made lists, held until the transaction ends: two changes that come together stand in
     * line for it, instead of each waiting for what the other has taken.
     *
     * @return string the library it belongs to
     */
    private function lockedManualCollection(Identity $identity, int $id): string
    {
        $statement = $this->database->prepare(
            'SELECT media_kind, rules_json FROM user_collections WHERE id = :id AND user_id = :user_id FOR UPDATE'
        );
        $statement->execute(['id' => $id, 'user_id' => $identity->userId]);
        $collection = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($collection)) {
            throw new CatalogItemNotFoundException('Kolekcja nie istnieje.');
        }
        if ($collection['rules_json'] !== null) {
            throw new BridgeRequestException('Inteligentna kolekcja jest wyliczana z reguł.');
        }
        return (string) $collection['media_kind'];
    }

    /** Moves a list up "recently changed". */
    private function touchCollection(int $id): void
    {
        $this->database->prepare('UPDATE user_collections SET updated_at = CURRENT_TIMESTAMP(6) WHERE id = :id')->execute(['id' => $id]);
    }

    /** A name to order by: numbers by their value, and a Polish letter right after the plain one, not after "z". */
    private static function nameKey(string $name): string
    {
        return strtr(mb_strtolower($name, 'UTF-8'), [
            'ą' => "a\x7F", 'ć' => "c\x7F", 'ę' => "e\x7F", 'ł' => "l\x7F", 'ń' => "n\x7F", 'ó' => "o\x7F", 'ś' => "s\x7F", 'ź' => "z\x7E", 'ż' => "z\x7F",
        ]);
    }

    /** @param array<string, mixed> $payload */
    public function deleteCollection(Identity $identity, array $payload): array
    {
        // One's own list may always be thrown away, and hidden again: a group that lost the right to make or
        // share them would otherwise leave its members' lists in public for good.
        $id = Input::positiveId($payload['collection_id'] ?? null);
        $statement = $this->database->prepare(
            'DELETE FROM user_collections WHERE id = :id AND user_id = :user_id'
        );
        $statement->execute(['id' => $id, 'user_id' => $identity->userId]);
        if ($statement->rowCount() !== 1) {
            throw new CatalogItemNotFoundException('Kolekcja nie istnieje.');
        }
        $this->trail->audit($identity->userId, 'collection.delete', 'collection', (string) $id, null);
        return ['success' => true];
    }

    /** @param array<string, mixed> $payload */
    public function setCollectionShared(Identity $identity, array $payload): array
    {
        $id = Input::positiveId($payload['collection_id'] ?? null);
        $shared = $payload['shared'] ?? null;
        if (!is_bool($shared)) {
            throw new BridgeRequestException();
        }
        if ($shared) {
            $this->access->assertPermission($identity, 'can_share');
        }
        $statement = $this->database->prepare(
            'UPDATE user_collections SET is_shared = :shared, updated_at = CURRENT_TIMESTAMP(6)
             WHERE id = :id AND user_id = :user_id'
        );
        $statement->execute([
            'shared' => (int) $shared,
            'id' => $id,
            'user_id' => $identity->userId,
        ]);
        if ($statement->rowCount() !== 1) {
            $this->ownedCollection($identity, $id);
        }
        $this->trail->audit($identity->userId, 'collection.share', 'collection', (string) $id, ['shared' => $shared]);
        return ['success' => true, 'shared' => $shared];
    }

    /**
     * A vote on the playlist itself.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function rateCollection(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_rate');
        $collectionId = Input::positiveId($payload['collection_id'] ?? null);
        if (!array_key_exists('rating', $payload)) {
            throw new BridgeRequestException();
        }
        $rating = PlaybackActions::ratingValue($payload['rating']);
        // Reading the row is the access check: an own list, or one shared with us.
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->access->assertLibraryAccess($identity, (string) $collection['media_kind']);
        if ($rating === null) {
            $statement = $this->database->prepare(
                'DELETE FROM user_collection_ratings
                 WHERE user_id = :user_id AND collection_id = :collection_id'
            );
            $statement->execute(['user_id' => $identity->userId, 'collection_id' => $collectionId]);
        } else {
            $statement = $this->database->prepare(
                'INSERT INTO user_collection_ratings (user_id, collection_id, rating)
                 VALUES (:user_id, :collection_id, :rating)
                 ON DUPLICATE KEY UPDATE rating = VALUES(rating)'
            );
            $statement->execute([
                'user_id' => $identity->userId,
                'collection_id' => $collectionId,
                'rating' => $rating,
            ]);
        }
        $this->trail->audit($identity->userId, 'collection.rating', 'collection', (string) $collectionId, [
            'rating' => $rating,
        ]);
        return $this->collectionRatingSummary($identity->userId, $collectionId);
    }

    /**
     * Put files on a list, at its end and in the order given, or take them off it.
     *
     * @param array<string, mixed> $payload
     * @return array{changed:list<int>} what really came or went, which is what taking it back has to name
     */
    public function setCollectionItems(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $collectionId = Input::positiveId($payload['collection_id'] ?? null);
        $included = $payload['included'] ?? true;
        if (!is_bool($included)) {
            throw new BridgeRequestException();
        }
        $ids = Input::itemIds($payload);
        $this->database->beginTransaction();
        try {
            $library = $this->lockedManualCollection($identity, $collectionId);
            // Adding is checked against the library and the caller's rights; taking an item off one's own list is
            // not, so a track that has since become unreachable can still be removed rather than stick there for
            // good.
            if ($included) {
                $ids = $this->access->reachableItems($identity, $ids, $library === 'music' ? 'audio' : 'video', $library);
            }
            $holders = implode(', ', array_fill(0, count($ids), '?'));
            $statement = $this->database->prepare("SELECT media_item_id FROM user_collection_items WHERE collection_id = ? AND media_item_id IN ({$holders})");
            $statement->execute([$collectionId, ...$ids]);
            $there = array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
            $changed = array_values($included ? array_diff($ids, $there) : array_intersect($ids, $there));
            if ($changed !== []) {
                if ($included) {
                    $last = $this->database->prepare('SELECT COALESCE(MAX(position), 0) FROM user_collection_items WHERE collection_id = ?');
                    $last->execute([$collectionId]);
                    $position = (int) $last->fetchColumn();
                    $rows = [];
                    foreach ($changed as $itemId) {
                        array_push($rows, $collectionId, $itemId, ++$position);
                    }
                    $this->database->prepare('INSERT INTO user_collection_items (collection_id, media_item_id, position) VALUES '
                        . implode(', ', array_fill(0, count($changed), '(?, ?, ?)')))->execute($rows);
                } else {
                    $holders = implode(', ', array_fill(0, count($changed), '?'));
                    $this->database->prepare("DELETE FROM user_collection_items WHERE collection_id = ? AND media_item_id IN ({$holders})")->execute([$collectionId, ...$changed]);
                }
                $this->touchCollection($collectionId);
                $this->trail->audit($identity->userId, 'collection.item', 'collection', (string) $collectionId,
                    (count($changed) === 1 ? ['media_item_id' => $changed[0]] : ['items' => count($changed)]) + ['included' => $included]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['changed' => $changed];
    }

    /**
     * How many items rules find for their author, before a list is saved with them.
     *
     * @param array<string, mixed> $payload
     * @return array{count:int}
     */
    public function countByRules(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $kind = $payload['media_kind'] ?? null;
        $rules = CollectionRules::collectionRules($payload['rules'] ?? null);
        if (!in_array($kind, ['music', 'movies'], true) || $rules === null) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        $this->access->assertLibraryAccess($identity, $kind);
        [$join, $filter, $params] = self::collectionScopeSql(['media_kind' => $kind, 'owner_id' => $identity->userId], $rules);
        $statement = $this->database->prepare('SELECT COUNT(*)' . self::collectionItemFrom($join, false, $filter) . $filter);
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->execute();
        return ['count' => (int) $statement->fetchColumn()];
    }

    /**
     * One page of a playlist, in the order the caller asked for.
     *
     * @return array<string, mixed>
     */
    public function collectionPage(
        Identity $identity,
        int $collectionId,
        int $page = 1,
        int $limit = 100,
        string $shuffleSeed = '',
        int $shuffleOffset = 0,
        string $sort = 'position',
        ?int $aroundItemId = null
    ): array {
        if (
            $page < 1 || $page > 10000 || $limit < 1 || $limit > 100
            || $shuffleOffset < 0 || $shuffleOffset > 1000000
            || !in_array($sort, self::COLLECTION_SORTS, true)
            || ($shuffleSeed !== '' && preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $shuffleSeed) !== 1)
            || ($sort === 'random' && $shuffleSeed === '')
        ) {
            throw new BridgeRequestException();
        }
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->access->assertLibraryAccess($identity, (string) $collection['media_kind']);
        $rules = CollectionRules::storedRules($collection);
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = self::collectionOrderSql($sort, is_array($rules));
        $offset = $shuffleOffset > 0 ? $shuffleOffset : ($page - 1) * $limit;
        $queueRating = (string) ($collection['queue_rating'] ?? 'inherit');
        $queueFavorite = (string) ($collection['queue_favorite'] ?? 'inherit');
        // The author's stars are a second set of columns, not a replacement for the reader's: a list can show "the
        // owner's rating" while the reader still rates from the same rows, and both are wanted at once.
        $ownerId = (int) $collection['user_id'];
        $withOwner = $queueRating === 'owner' || $queueFavorite === 'owner';
        $total = $this->collectionEntryCount($identity, $collection, $rules);
        if ($aroundItemId !== null) {
            $ranked = $this->database->prepare(
                "SELECT ranked.place FROM (SELECT mi.id, ROW_NUMBER() OVER (ORDER BY {$order}) AS place"
                . self::collectionItemFrom($join, false, $filter . $order) . $filter . ') ranked WHERE ranked.id = :around_id'
            );
            Input::bindIdentity($ranked, $identity);
            Input::bindParams($ranked, $params);
            if ($sort === 'random') {
                $ranked->bindValue(':collection_shuffle_seed', $shuffleSeed, PDO::PARAM_STR);
            }
            $ranked->bindValue(':around_id', $aroundItemId, PDO::PARAM_INT);
            $ranked->execute();
            $place = $ranked->fetchColumn();
            if ($place !== false) {
                $offset = max(0, min($total - $limit, (int) $place - 1 - intdiv($limit, 3)));
            }
        }
        $statement = $this->database->prepare(
            self::collectionItemSelect($join, $withOwner, $filter . $order) . $filter .
            " ORDER BY {$order}
              LIMIT :row_limit OFFSET :row_offset"
        );
        Input::bindIdentity($statement, $identity);
        if ($withOwner) {
            $statement->bindValue(':owner_rating_user_id', $ownerId, PDO::PARAM_INT);
        }
        Input::bindParams($statement, $params);
        if ($sort === 'random') {
            $statement->bindValue(':collection_shuffle_seed', $shuffleSeed, PDO::PARAM_STR);
        }
        $statement->bindValue(':row_limit', $limit + 1, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', $offset, PDO::PARAM_INT);
        $statement->execute();
        $rows = $statement->fetchAll(PDO::FETCH_ASSOC);
        $hasMore = count($rows) > $limit;
        if ($hasMore) {
            array_pop($rows);
        }
        $artwork = $this->collectionsWithArtwork([$collectionId]);
        return [
            'collection' => [
                'id' => (int) $collection['id'],
                'owner_id' => (int) $collection['user_id'],
                'owner_name' => (string) ($collection['owner_name'] ?? ''),
                'name' => (string) $collection['name'],
                'description' => (string) ($collection['description'] ?? ''),
                'media_kind' => (string) $collection['media_kind'],
                'is_smart' => is_array($rules),
                'rules' => is_array($rules) ? $rules : null,
                'is_shared' => (int) ($collection['is_shared'] ?? 0) === 1,
                'is_owned' => (int) ($collection['user_id'] ?? $identity->userId) === $identity->userId,
                'queue_rating' => $queueRating,
                'queue_favorite' => $queueFavorite,
                'has_artwork' => $artwork !== [],
                'artwork_revision' => $artwork[$collectionId] ?? '',
            ],
            'items' => MediaItem::withSavedPositions($this->database, $identity, array_map([self::class, 'publicCollectionItem'], $rows)),
            'page' => $page,
            'has_more' => $hasMore,
            'offset' => $offset,
            'total' => $total,
            'sort' => $sort,
        ];
    }

    /** ORDER BY for one playlist order. */
    private static function collectionOrderSql(string $sort, bool $isSmart): string
    {
        $title = 'COALESCE(mo.title, mi.title)';
        return match ($sort) {
            'title_asc' => "{$title}, mi.id",
            'title_desc' => "{$title} DESC, mi.id DESC",
            'own_rating_desc' => "COALESCE(ur.rating, 0) DESC, {$title}, mi.id",
            'rating_desc' => "COALESCE(ra.avg_rating, 0) DESC, COALESCE(ra.rating_count, 0) DESC, {$title}, mi.id",
            'plays_desc' => "COALESCE(mpt.play_count, 0) DESC, {$title}, mi.id",
            'added_desc' => $isSmart ? 'mi.created_at DESC, mi.id DESC' : 'uci.added_at DESC, uci.position DESC, mi.id DESC',
            'random' => "SHA2(CONCAT(:collection_shuffle_seed, ':', mi.id), 256), mi.id",
            default => $isSmart ? "{$title}, mi.id" : 'uci.position, mi.id',
        };
    }

    /**
     * Up to PREVIEW_CANDIDATES tracks a playlist can borrow a cover from.
     *
     * @param array<string, mixed> $collection
     * @param array<string, mixed>|null $rules
     * @return array<int, array{id:int,kind:string}>
     */
    private function collectionPreviewCandidates(Identity $identity, array $collection, ?array $rules): array
    {
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = is_array($rules) ? 'mi.id' : 'uci.position, mi.id';
        $statement = $this->database->prepare(
            'SELECT mi.id, mi.media_kind' . self::collectionItemFrom($join, false, $filter) . $filter .
            " ORDER BY {$order}
              LIMIT " . self::PREVIEW_CANDIDATES
        );
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->execute();
        return array_map(
            static fn (array $row): array => ['id' => (int) $row['id'], 'kind' => (string) $row['media_kind']],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /**
     * Media item identifiers of a whole playlist, for a ZIP transfer.
     *
     * @return array<int, int>
     */
    public function archiveCollectionItemIds(Identity $identity, int $collectionId, int $maximum = 1000): array
    {
        if ($maximum < 1 || $maximum > 1000) {
            throw new BridgeRequestException();
        }
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->access->assertLibraryAccess($identity, (string) $collection['media_kind']);
        $rules = CollectionRules::storedRules($collection);
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = is_array($rules) ? 'mi.id' : 'uci.position, mi.id';
        $statement = $this->database->prepare(
            'SELECT mi.id' . self::collectionItemFrom($join, false, $filter) . $filter .
            " ORDER BY {$order}
              LIMIT :row_limit"
        );
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->bindValue(':row_limit', $maximum + 1, PDO::PARAM_INT);
        $statement->execute();
        return ArchiveSelection::archived($statement->fetchAll(PDO::FETCH_COLUMN), $maximum);
    }

    /**
     * Every entry of a playlist as a light row, in the list's own order.
     *
     * @param array<string, mixed> $collection
     * @return list<array{id:int,title:string,artist:?string,media_kind:string,duration_ms:?int,fingerprint:?string}>
     */
    public function collectionEntries(
        Identity $identity,
        array $collection,
        int $limit,
        ?int $onlyItem = null
    ): array {
        $rules = CollectionRules::storedRules($collection);
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        if ($onlyItem !== null) {
            $filter .= ' AND mi.id = :only_item';
            $params['only_item'] = $onlyItem;
        }
        $select = 'SELECT mi.id, mi.relative_path, mi.media_kind, mi.duration_ms, mi.content_fingerprint,
                    COALESCE(mo.title, mi.title) AS title, COALESCE(mo.artist, mi.artist) AS artist';
        $order = self::collectionOrderSql('position', is_array($rules));
        $statement = $this->database->prepare(
            $select . self::collectionItemFrom($join, false, $select . $filter . $order) . $filter
            . ' ORDER BY ' . $order
            . ' LIMIT :row_limit'
        );
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->bindValue(':row_limit', max(1, $limit), PDO::PARAM_INT);
        $statement->execute();
        return array_map(static function (array $row): array {
            $path = is_string($row['relative_path'] ?? null) ? $row['relative_path'] : '';
            $title = is_string($row['title'] ?? null) ? trim($row['title']) : '';
            return [
                'id' => (int) $row['id'],
                'title' => $title !== '' ? $title : substr((string) strrchr('/' . $path, '/'), 1),
                'artist' => Input::optionalString($row['artist'] ?? null),
                'media_kind' => (string) $row['media_kind'],
                'duration_ms' => $row['duration_ms'] === null ? null : (int) $row['duration_ms'],
                'fingerprint' => $row['content_fingerprint'] === null ? null : (string) $row['content_fingerprint'],
            ];
        }, $statement->fetchAll(PDO::FETCH_ASSOC));
    }

    /**
     * How many entries a playlist has, counted over the bare joins.
     *
     * @param array<string, mixed> $collection
     * @param array<string, mixed>|null $rules
     */
    private function collectionEntryCount(Identity $identity, array $collection, ?array $rules): int
    {
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $statement = $this->database->prepare(
            'SELECT COUNT(*)' . self::collectionItemFrom($join, false, $filter) . $filter
        );
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /**
     * A playlist as a guest link to it may show it right now, read as the account that made the link.
     *
     * @return array{items: list<array<string, mixed>>, total: int}
     */
    public function guestCollection(Identity $author, int $collectionId, int $limit, ?int $onlyItem = null): array
    {
        $collection = $this->accessibleCollection($author, $collectionId);
        $this->access->assertLibraryAccess($author, (string) $collection['media_kind']);
        $items = $this->collectionEntries($author, $collection, $limit, $onlyItem);
        return [
            'items' => $items,
            'total' => $onlyItem !== null
                ? count($items)
                : $this->collectionEntryCount($author, $collection, CollectionRules::storedRules($collection)),
        ];
    }

    /** @return array{mime_type:string,image_data:string}|null */
    public function collectionArtwork(Identity $identity, int $collectionId): ?array
    {
        $collection = $this->accessibleCollection($identity, $collectionId);
        // The cover belongs to the list, and the list to one library: the same
        // rule as reading the list itself.
        $this->access->assertLibraryAccess($identity, (string) $collection['media_kind']);
        $statement = $this->database->prepare(
            'SELECT mime_type, image_data FROM user_collection_artwork WHERE collection_id = :id LIMIT 1'
        );
        $statement->execute(['id' => $collectionId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row) || !is_string($row['image_data'] ?? null)) {
            return null;
        }
        return ['mime_type' => (string) $row['mime_type'], 'image_data' => $row['image_data']];
    }

    /**
     * Set or clear the own cover of a playlist.
     *
     * @param array<string, mixed> $payload
     */
    public function saveCollectionArtwork(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_create_collections');
        $collectionId = Input::positiveId($payload['collection_id'] ?? null);
        $this->ownedCollection($identity, $collectionId);
        $dataUrl = $payload['data_url'] ?? null;
        if ($dataUrl === null) {
            $this->database->prepare(
                'DELETE FROM user_collection_artwork WHERE collection_id = :id'
            )->execute(['id' => $collectionId]);
            $this->touchCollection($collectionId);
            $this->trail->audit($identity->userId, 'collection.artwork_remove', 'collection', (string) $collectionId, null);
            return ['success' => true, 'removed' => true];
        }
        [$mimeType, $image] = ArtworkAndTags::decodeArtwork($dataUrl);
        $statement = $this->database->prepare(
            'INSERT INTO user_collection_artwork (collection_id, mime_type, image_data, content_hash, updated_by)
             VALUES (:id, :mime_type, :image_data, :content_hash, :updated_by)
             ON DUPLICATE KEY UPDATE mime_type = VALUES(mime_type), image_data = VALUES(image_data),
               content_hash = VALUES(content_hash), updated_by = VALUES(updated_by)'
        );
        $statement->bindValue(':id', $collectionId, PDO::PARAM_INT);
        $statement->bindValue(':mime_type', $mimeType, PDO::PARAM_STR);
        $statement->bindValue(':image_data', $image, PDO::PARAM_LOB);
        $statement->bindValue(':content_hash', hash('sha256', $image, true), PDO::PARAM_LOB);
        $statement->bindValue(':updated_by', $identity->userId, PDO::PARAM_INT);
        $statement->execute();
        $this->touchCollection($collectionId);
        $this->trail->audit($identity->userId, 'collection.artwork', 'collection', (string) $collectionId, [
            'mime_type' => $mimeType, 'bytes' => strlen($image),
        ]);
        return ['success' => true, 'removed' => false];
    }

    /**
     * Which of the given playlists have an own cover, and at what revision.
     *
     * @param array<int, int> $collectionIds
     * @return array<int, string> collection id -> revision token
     */
    private function collectionsWithArtwork(array $collectionIds): array
    {
        if ($collectionIds === []) {
            return [];
        }
        $placeholders = implode(',', array_fill(0, count($collectionIds), '?'));
        $statement = $this->database->prepare(
            "SELECT collection_id, LEFT(HEX(content_hash), 16) AS revision
               FROM user_collection_artwork WHERE collection_id IN ({$placeholders})"
        );
        $statement->execute($collectionIds);
        $found = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $found[(int) $row['collection_id']] = (string) $row['revision'];
        }
        return $found;
    }

    /** @return array<string, mixed> */
    private function ownedCollection(Identity $identity, int $collectionId): array
    {
        $statement = $this->database->prepare(
            'SELECT id, name, description, media_kind, rules_json, is_shared, queue_rating, queue_favorite
             FROM user_collections WHERE id = :id AND user_id = :user_id LIMIT 1'
        );
        $statement->execute(['id' => $collectionId, 'user_id' => $identity->userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Kolekcja nie istnieje.');
        }
        return $row;
    }

    /** @return array<string, mixed> */
    public function accessibleCollection(Identity $identity, int $collectionId): array
    {
        $statement = $this->database->prepare(
            'SELECT uc.id, uc.user_id, u.username AS owner_name, uc.name, uc.description,
                    uc.media_kind, uc.rules_json, uc.is_shared, uc.queue_rating, uc.queue_favorite
             FROM user_collections uc
             INNER JOIN users u ON u.id = uc.user_id
             WHERE uc.id = :id AND (uc.user_id = :user_id OR uc.is_shared = 1)
             LIMIT 1'
        );
        $statement->execute(['id' => $collectionId, 'user_id' => $identity->userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Playlista nie istnieje albo nie została udostępniona.');
        }
        if ((int) $row['user_id'] !== $identity->userId) {
            $this->access->assertPermission($identity, 'can_browse_collections');
        }
        return $row;
    }

    /** @return array{item_count:int,items_avg_rating:float,items_rating_count:int,total_play_count:int} */
    private static function emptyCollectionStatistics(): array
    {
        return ['item_count' => 0, 'items_avg_rating' => 0.0, 'items_rating_count' => 0, 'total_play_count' => 0];
    }

    /**
     * Statistics for every manual list in one grouped query.
     *
     * @param array<int, int> $collectionIds
     * @return array<int, array{item_count:int,items_avg_rating:float,items_rating_count:int,total_play_count:int}>
     */
    private function manualCollectionStatistics(array $collectionIds): array
    {
        if ($collectionIds === []) {
            return [];
        }
        $placeholders = implode(',', array_fill(0, count($collectionIds), '?'));
        $statement = $this->database->prepare(
            "SELECT uci.collection_id,
                    COUNT(*) AS item_count,
                    COALESCE(SUM(mpt.play_count), 0) AS total_play_count,
                    COALESCE(SUM(ra.rating_count), 0) AS items_rating_count,
                    CASE WHEN COALESCE(SUM(ra.rating_count), 0) = 0 THEN 0
                         ELSE SUM(ra.avg_rating * ra.rating_count) / SUM(ra.rating_count)
                    END AS items_avg_rating
               FROM user_collection_items uci
               INNER JOIN user_collections uc ON uc.id = uci.collection_id
               INNER JOIN media_items mi
                       ON mi.id = uci.media_item_id
                      AND mi.deleted_at IS NULL
                      AND mi.catalog_status = 'ready'
                      AND mi.media_kind = CASE WHEN uc.media_kind = 'music' THEN 'audio' ELSE 'video' END
               INNER JOIN media_roots mr
                       ON mr.id = mi.root_id AND mr.is_enabled = 1
                      AND mr.media_kind IN (uc.media_kind, 'mixed')
               LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
               LEFT JOIN " . LibraryRules::RATINGS_SQL . " ra ON ra.media_item_id = mi.id
              WHERE uci.collection_id IN ({$placeholders})
              GROUP BY uci.collection_id"
        );
        $statement->execute($collectionIds);
        $statistics = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $statistics[(int) $row['collection_id']] = [
                'item_count' => (int) $row['item_count'],
                'items_avg_rating' => round((float) $row['items_avg_rating'], 2),
                'items_rating_count' => (int) $row['items_rating_count'],
                'total_play_count' => (int) $row['total_play_count'],
            ];
        }
        return $statistics;
    }

    /**
     * Cover candidates for every manual list in one query.
     *
     * @param array<int, int> $collectionIds
     * @return array<int, array<int, array{id:int,kind:string}>>
     */
    private function manualCollectionPreviewCandidates(array $collectionIds): array
    {
        if ($collectionIds === []) {
            return [];
        }
        $placeholders = implode(',', array_fill(0, count($collectionIds), '?'));
        $statement = $this->database->prepare(
            "SELECT collection_id, media_item_id, media_kind FROM (
                SELECT uci.collection_id, mi.id AS media_item_id, mi.media_kind,
                       ROW_NUMBER() OVER (
                           PARTITION BY uci.collection_id ORDER BY uci.position, mi.id
                       ) AS candidate_rank
                  FROM user_collection_items uci
                  INNER JOIN user_collections uc ON uc.id = uci.collection_id
                  INNER JOIN media_items mi
                          ON mi.id = uci.media_item_id
                         AND mi.deleted_at IS NULL
                         AND mi.catalog_status = 'ready'
                         AND mi.media_kind = CASE WHEN uc.media_kind = 'music' THEN 'audio' ELSE 'video' END
                  INNER JOIN media_roots mr
                          ON mr.id = mi.root_id AND mr.is_enabled = 1
                         AND mr.media_kind IN (uc.media_kind, 'mixed')
                 WHERE uci.collection_id IN ({$placeholders})
             ) ranked
             WHERE candidate_rank <= " . self::PREVIEW_CANDIDATES
        );
        $statement->execute($collectionIds);
        $candidates = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $candidates[(int) $row['collection_id']][] = [
                'id' => (int) $row['media_item_id'],
                'kind' => (string) $row['media_kind'],
            ];
        }
        return $candidates;
    }

    private function collectionStatistics(Identity $identity, array $collection): array
    {
        $rules = $collection['rules'] ?? null;
        [$join, $filter, $params] = self::collectionScopeSql($collection, is_array($rules) ? $rules : null);
        $sql = 'SELECT COUNT(*) AS item_count,
                       COALESCE(SUM(COALESCE(mpt.play_count, 0)), 0) AS total_play_count,
                       COALESCE(SUM(COALESCE(ra.rating_count, 0)), 0) AS items_rating_count,
                       CASE WHEN COALESCE(SUM(COALESCE(ra.rating_count, 0)), 0) = 0 THEN 0
                            ELSE SUM(COALESCE(ra.avg_rating, 0) * COALESCE(ra.rating_count, 0))
                                 / SUM(COALESCE(ra.rating_count, 0))
                       END AS items_avg_rating';
        $statement = $this->database->prepare($sql . self::collectionItemFrom($join, false, $sql . $filter) . $filter);
        Input::bindIdentity($statement, $identity);
        Input::bindParams($statement, $params);
        $statement->execute();
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            return self::emptyCollectionStatistics();
        }
        return [
            'item_count' => (int) ($row['item_count'] ?? 0),
            'items_avg_rating' => round((float) ($row['items_avg_rating'] ?? 0), 2),
            'items_rating_count' => (int) ($row['items_rating_count'] ?? 0),
            'total_play_count' => (int) ($row['total_play_count'] ?? 0),
        ];
    }

    /**
     * @param bool $withOwner Also project the playlist owner's own rating and
     *   favourite mark, for a list that chose to show them. Requires the caller
     *   to bind :owner_rating_user_id.
     */
    public static function collectionItemSelect(string $extraJoin, bool $withOwner, string $filterAndOrder): string
    {
        // The same columns every other listing selects (MediaItem::ITEM_COLUMNS).
        $projection = 'SELECT ' . MediaItem::ITEM_COLUMNS
                . ($withOwner ? ', uro.rating AS owner_rating, COALESCE(uro.favorite, 0) AS owner_favorite' : '');
        return $projection . self::collectionItemFrom($extraJoin, $withOwner, $projection . $filterAndOrder);
    }

    /** The FROM/JOIN half of a collection item query. */
    private static function collectionItemFrom(string $extraJoin, bool $withOwner, string $referencedBy): string
    {
        $uses = static fn (string $alias): bool => preg_match('/\b' . $alias . '\./', $referencedBy) === 1;
        // A second pass over user_ratings, for the playlist's owner rather than for whoever is reading.
        $owner = $withOwner
            ? ' LEFT JOIN user_ratings uro ON uro.media_item_id = mi.id AND uro.user_id = :owner_rating_user_id'
            : '';
        return " FROM media_items mi
                INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                {$extraJoin}"
            . ($uses('mo') ? '
                LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id' : '')
            . ($uses('ur') ? '
                LEFT JOIN user_ratings ur ON ur.media_item_id = mi.id AND ur.user_id = :rating_user_id' : '')
            . ($uses('ps') ? '
                LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = :playback_user_id' : '')
            . ($uses('rur') ? '
                LEFT JOIN user_ratings rur ON rur.media_item_id = mi.id AND rur.user_id = :author_rating_user_id' : '')
            . ($uses('rps') ? '
                LEFT JOIN playback_stats rps ON rps.media_item_id = mi.id AND rps.user_id = :author_playback_user_id' : '')
            . ($uses('mpt') ? '
                LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id' : '')
            . ($uses('opa') ? '
                LEFT JOIN (
                  SELECT media_item_id, MAX(last_played_at) AS last_played_at
                  FROM playback_stats WHERE user_id <> :author_other_user_id AND user_id NOT IN (' . PlaybackActions::UNCOUNTED_LISTENERS_SQL . ')
                  GROUP BY media_item_id
                ) opa ON opa.media_item_id = mi.id' : '')
            . ($uses('ups') ? '
                LEFT JOIN (
                  SELECT media_item_id, SUM(play_count) AS play_count
                  FROM playback_stats WHERE user_id <> :author_uncounted_user_id AND user_id IN (' . PlaybackActions::UNCOUNTED_LISTENERS_SQL . ')
                  GROUP BY media_item_id
                ) ups ON ups.media_item_id = mi.id' : '')
            . ($uses('ra') ? '
                LEFT JOIN ' . LibraryRules::RATINGS_SQL . ' ra ON ra.media_item_id = mi.id' : '')
            . $owner;
    }

    /**
     * Which items make up one playlist, as SQL every reading of it shares.
     *
     * @param array<string, mixed> $collection
     * @param array<string, mixed>|null $rules
     * @return array{0:string,1:string,2:array<string, int|float|string>}
     */
    private static function collectionScopeSql(array $collection, ?array $rules): array
    {
        $params = [];
        $ruleWhere = '';
        $join = '';
        if (is_array($rules)) {
            [$ruleWhere, $params] = CollectionRules::collectionRuleSql($rules);
            // The joins these name come only with a rule that needs them (collectionItemFrom).
            $author = (int) ($collection['user_id'] ?? $collection['owner_id']);
            foreach (['rur' => 'author_rating_user_id', 'rps' => 'author_playback_user_id', 'opa' => 'author_other_user_id', 'ups' => 'author_uncounted_user_id'] as $alias => $name) {
                if (str_contains($ruleWhere, "{$alias}.")) {
                    $params[$name] = $author;
                }
            }
        } else {
            $join = ' INNER JOIN user_collection_items uci
                       ON uci.media_item_id = mi.id AND uci.collection_id = :collection_id';
            $params['collection_id'] = (int) $collection['id'];
        }
        $where = ' WHERE ' . LibraryRules::filesSql((string) $collection['media_kind']) . "
                     AND mi.deleted_at IS NULL
                     AND mi.catalog_status = 'ready'" . $ruleWhere;
        return [$join, $where, $params];
    }

    /** @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private static function publicCollectionItem(array $row): array
    {
        // Present only when the playlist asked for its author's opinion; absent rather than null, so "the owner has
        // not rated this" and "nobody asked for the owner's rating" stay distinguishable on the client.
        $owner = array_key_exists('owner_rating', $row)
            ? [
                'owner_rating' => $row['owner_rating'] === null ? null : (float) $row['owner_rating'],
                'owner_favorite' => (int) ($row['owner_favorite'] ?? 0) === 1,
            ]
            : [];
        // The item itself is the one every listing draws; a playlist adds only its author's opinion.
        return MediaItem::publicItem($row) + $owner;
    }

    /**
     * How one playlist stands after a vote.
     *
     * @return array{user_rating: float|null, avg_rating: float, rating_count: int}
     */
    private function collectionRatingSummary(int $userId, int $collectionId): array
    {
        $summary = $this->collectionRatings($userId, [$collectionId]);
        return $summary[$collectionId] ?? ['user_rating' => null, 'avg_rating' => 0.0, 'rating_count' => 0];
    }

    /**
     * The same for a whole shelf of playlists, in one query.
     *
     * @param array<int, int> $collectionIds
     * @return array<int, array{user_rating: float|null, avg_rating: float, rating_count: int}>
     */
    private function collectionRatings(int $userId, array $collectionIds): array
    {
        if ($collectionIds === []) {
            return [];
        }
        $placeholders = implode(',', array_fill(0, count($collectionIds), '?'));
        $statement = $this->database->prepare(
            "SELECT collection_id,
                    AVG(rating) AS avg_rating,
                    COUNT(*) AS rating_count,
                    MAX(CASE WHEN user_id = ? THEN rating END) AS user_rating
               FROM user_collection_ratings
              WHERE collection_id IN ({$placeholders})
              GROUP BY collection_id"
        );
        $statement->execute(array_merge([$userId], array_values($collectionIds)));
        $ratings = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $ratings[(int) $row['collection_id']] = [
                'user_rating' => $row['user_rating'] === null ? null : (float) $row['user_rating'],
                'avg_rating' => round((float) $row['avg_rating'], 1),
                'rating_count' => (int) $row['rating_count'],
            ];
        }
        return $ratings;
    }
}
