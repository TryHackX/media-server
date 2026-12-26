<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What an account may do and which libraries it may reach, asked before anything is read or changed. */
final class Access
{
    /**
     * Per-request effective permissions, by account.
     *
     * @var array<int, array<string, bool|int|string>>
     */
    private array $effectivePermissions = [];

    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * An item the caller may act on: it exists, it is of the expected kind, and it sits in a library the caller's group
     * can reach.
     *
     * @param string|list<string>|null $kind One kind, several, or any.
     */
    public function assertItem(
        Identity $identity,
        int $itemId,
        string|array|null $kind = null,
        ?string $library = null
    ): void {
        $kinds = $kind === null ? [] : (is_array($kind) ? array_values($kind) : [$kind]);
        $sql = "SELECT mi.media_kind, mr.media_kind AS root_kind
                FROM media_items mi
                INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                WHERE mi.id = :id AND mi.deleted_at IS NULL
                AND mi.catalog_status = 'ready'";
        $params = ['id' => $itemId];
        if ($kinds !== []) {
            $placeholders = [];
            foreach ($kinds as $position => $value) {
                $placeholders[] = ':kind' . $position;
                $params['kind' . $position] = $value;
            }
            $sql .= ' AND mi.media_kind IN (' . implode(', ', $placeholders) . ')';
        }
        $statement = $this->database->prepare($sql . ' LIMIT 1');
        $statement->execute($params);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Plik jest niedostępny.');
        }
        $rootKind = (string) $row['root_kind'];
        if ($library !== null && !in_array($rootKind, [$library, 'mixed'], true)) {
            throw new CatalogItemNotFoundException('Ten plik nie należy do tej biblioteki.');
        }
        if (!$this->rootAccessible($identity, $rootKind)) {
            throw new BridgeAuthorizationException('Ta biblioteka jest niedostępna dla Twojej grupy.');
        }
    }

    /** Whether an item exists and sits in a library the caller can reach; for callers that drop an unreachable item quietly instead of refusing. */
    public function itemAccessible(Identity $identity, int $itemId): bool
    {
        $statement = $this->database->prepare(
            'SELECT mr.media_kind FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             WHERE mi.id = :id LIMIT 1'
        );
        $statement->execute(['id' => $itemId]);
        $rootKind = $statement->fetchColumn();
        return is_string($rootKind) && $this->rootAccessible($identity, $rootKind);
    }

    /**
     * Those of the files that are there and open to whoever asks. One alone is refused with its reason; of many, the
     * ones that went away since the page was drawn are left out.
     *
     * @param non-empty-list<int> $ids
     * @return non-empty-list<int>
     */
    public function reachableItems(Identity $identity, array $ids, string|array $kind, ?string $library = null): array
    {
        if (count($ids) > 1) {
            $kinds = (array) $kind;
            $statement = $this->database->prepare(
                "SELECT mi.id, mr.media_kind FROM media_items mi
                 INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                 WHERE mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND mi.media_kind IN (" . implode(', ', array_fill(0, count($kinds), '?')) . ')
                   AND mi.id IN (' . implode(', ', array_fill(0, count($ids), '?')) . ')'
            );
            $statement->execute([...$kinds, ...$ids]);
            $open = array_filter($statement->fetchAll(PDO::FETCH_KEY_PAIR), fn (string $root): bool =>
                ($library === null || in_array($root, [$library, 'mixed'], true)) && $this->rootAccessible($identity, $root));
            $left = array_values(array_filter($ids, static fn (int $id): bool => isset($open[$id])));
            if ($left !== []) {
                return $left;
            }
        }
        $this->assertItem($identity, $ids[0], $kind, $library);
        return [$ids[0]];
    }

    /**
     * Root kinds (`media_roots.media_kind`) whose files the caller may reach.
     *
     * @return list<string>
     */
    private function accessibleRootKinds(Identity $identity): array
    {
        if ($identity->isOperator()) {
            return ['music', 'movies', 'mixed'];
        }
        $effective = $this->effectivePermissionsFor($identity);
        return array_values(array_filter(
            ['music', 'movies', 'mixed'],
            static fn (string $rootKind): bool => PermissionGroups::opensSource($effective, $rootKind)
        ));
    }

    public function rootAccessible(Identity $identity, string $rootKind): bool
    {
        return in_array($rootKind, $this->accessibleRootKinds($identity), true);
    }

    /** `mr.media_kind IN (...)` for the roots the caller may reach, or a condition that matches nothing. */
    public function accessibleRootSql(Identity $identity, string $rootAlias = 'mr'): string
    {
        $kinds = $this->accessibleRootKinds($identity);
        return $kinds === []
            ? '1 = 0'
            : "{$rootAlias}.media_kind IN ('" . implode("', '", $kinds) . "')";
    }

    public function assertPermission(Identity $identity, string $permission): void
    {
        if ($identity->isOperator()) {
            return;
        }
        if (!in_array($permission, PermissionGroups::FLAGS, true)) {
            throw new BridgeAuthorizationException('Nieprawidłowe uprawnienie.');
        }
        // Resolve rights from the account's permission group — the same source the session and the download gateway
        // use — so an operator-defined group actually governs these actions instead of only hiding buttons.
        if (($this->effectivePermissionsFor($identity)[$permission] ?? false) !== true) {
            throw new BridgeAuthorizationException('Ta operacja jest wyłączona dla Twojej grupy.');
        }
    }

    /** @return array<string, bool|int|string> */
    public function effectivePermissionsFor(Identity $identity): array
    {
        return $this->effectivePermissions[$identity->userId]
            ??= (new PermissionGroups($this->database))->effective($identity->userId);
    }

    /**
     * Which libraries the caller's group may see.
     *
     * @return array{music:bool,movies:bool}
     */
    public function accessibleLibraries(Identity $identity): array
    {
        if ($identity->isOperator()) {
            return ['music' => true, 'movies' => true];
        }
        $effective = $this->effectivePermissionsFor($identity);
        return [
            'music' => ($effective['can_access_music'] ?? false) === true,
            'movies' => ($effective['can_access_movies'] ?? false) === true,
        ];
    }

    public function assertCanCreateCollections(Identity $identity): void
    {
        $this->assertPermission($identity, 'can_create_collections');
    }

    public function assertCanShare(Identity $identity): void
    {
        $this->assertPermission($identity, 'can_share');
    }

    public function assertCanRate(Identity $identity): void
    {
        $this->assertPermission($identity, 'can_rate');
    }

    public function assertCanFavorite(Identity $identity): void
    {
        $this->assertPermission($identity, 'can_favorite');
    }

    /** Refuse a library (music/movies) the caller's group does not cover. */
    public function assertLibraryAccess(Identity $identity, string $kind): void
    {
        $access = $this->accessibleLibraries($identity);
        if (($kind === 'music' && !$access['music']) || ($kind === 'movies' && !$access['movies'])) {
            throw new BridgeAuthorizationException('Ta biblioteka jest niedostępna dla Twojej grupy.');
        }
    }

    /**
     * Restrict an optional kind filter to the libraries the caller may see: a requested kind must be accessible, "both"
     * narrows to the accessible one, and '' means nothing at all is accessible.
     */
    public function narrowLibraryKind(Identity $identity, ?string $kind): ?string
    {
        $access = $this->accessibleLibraries($identity);
        if ($kind !== null) {
            $this->assertLibraryAccess($identity, $kind);
            return $kind;
        }
        if ($access['music'] && $access['movies']) {
            return null;
        }
        if ($access['music']) {
            return 'music';
        }
        return $access['movies'] ? 'movies' : '';
    }

    public static function assertAdmin(Identity $identity): void
    {
        if (!$identity->isOperator()) {
            throw new BridgeAuthorizationException('Wymagane są uprawnienia administratora.');
        }
    }
}
