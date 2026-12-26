<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What an account sees about itself and about others. */
final class Profiles
{
    private readonly Access $access;
    private readonly AuditLog $trail;
    private readonly Collections $collections;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
        $this->trail = new AuditLog($database);
        $this->collections = new Collections($database);
    }

    /** @return array<string, mixed> */
    public function account(Identity $identity, ?string $username = null): array
    {
        $profile = $this->profileSubject($identity, $username);
        $subjectId = (int) $profile['id'];
        $summary = $this->database->prepare(
            'SELECT
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :user_ratings AND rating IS NOT NULL) AS ratings,
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :user_favorites AND favorite = 1) AS favorites,
               (SELECT COALESCE(SUM(play_count), 0) FROM playback_stats WHERE user_id = :user_plays) AS plays'
        );
        $summary->execute([
            'user_ratings' => $subjectId,
            'user_favorites' => $subjectId,
            'user_plays' => $subjectId,
        ]);
        $counts = $summary->fetch(PDO::FETCH_ASSOC) ?: [];

        $collections = match (true) {
            $subjectId === $identity->userId => $this->collections->collections($identity, enforcePermission: false, namesOnly: true),
            $identity->isOperator() || ($this->access->effectivePermissionsFor($identity)['can_browse_collections'] ?? false) === true => $this->collections->collections($identity, null, 'all', 'public', false, ownerId: $subjectId),
            default => [],
        };
        return [
            'profile' => [
                'id' => $subjectId,
                'username' => (string) $profile['username'],
                'is_own' => $subjectId === $identity->userId,
                'is_public' => (bool) $profile['profile_public'],
            ],
            'summary' => [
                'ratings' => (int) ($counts['ratings'] ?? 0),
                'favorites' => (int) ($counts['favorites'] ?? 0),
                'plays' => (int) ($counts['plays'] ?? 0),
                'collections' => count($collections),
            ],
            'collections' => $collections,
        ];
    }

    /**
     * What an account played, loved or rated, a page at a time.
     *
     * @param string $filter of these only what is `unfinished`, `rated`, `unrated` or among the `favorites`; `all` is no filter
     * @return array{items:list<array<string, mixed>>,total:int}
     */
    public function accountEntries(
        Identity $identity,
        string $section,
        string $kind,
        string $sort,
        int $page,
        int $limit,
        ?string $username = null,
        string $randomSeed = '',
        string $filter = 'all',
        string $query = ''
    ): array {
        $profile = $this->profileSubject($identity, $username);
        $subjectId = (int) $profile['id'];
        $sections = ['recent', 'favorites', 'rated'];
        $kinds = ['all', 'music', 'movies'];
        $sorts = [
            // The last key leaves no ties: the database sorts equal rows anew for every page, and a title seen on
            // one page came back on the next while another was on neither.
            'newest' => ($section === 'recent' ? 'ps.last_played_at' : 'ur.updated_at') . ' DESC, mi.id DESC',
            'oldest' => ($section === 'recent' ? 'ps.last_played_at' : 'ur.updated_at') . ' ASC, mi.id ASC',
            'title_asc' => 'COALESCE(mo.title, mi.title) ASC, mi.id ASC',
            'own_rating_desc' => 'COALESCE(ur.rating, 0) DESC, COALESCE(mo.title, mi.title) ASC, mi.id',
            'average_rating_desc' => 'COALESCE(ra.avg_rating, 0) DESC, COALESCE(ra.rating_count, 0) DESC, mi.id',
            'own_plays_desc' => 'COALESCE(ps.play_count, 0) DESC, ps.last_played_at DESC, mi.id',
            'all_plays_desc' => 'COALESCE(mpt.play_count, 0) DESC, COALESCE(mo.title, mi.title) ASC, mi.id',
            'random' => "SHA2(CONCAT(:random_seed, ':', mi.id), 256)",
        ];
        $filters = [
            'all' => 'TRUE',
            'unfinished' => LibraryRules::unfinishedSql(),
            'rated' => 'ur.rating IS NOT NULL',
            'unrated' => 'ur.rating IS NULL',
            'favorites' => 'ur.favorite = 1',
        ];
        if (!in_array($section, $sections, true) || !in_array($kind, $kinds, true) || !isset($filters[$filter]) || mb_strlen($query) > 191
            || !isset($sorts[$sort]) || $page < 1 || $page > 10000 || $limit < 1 || $limit > 100
            || ($sort === 'random' && preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $randomSeed) !== 1)) {
            throw new BridgeRequestException();
        }
        $kind = $this->access->narrowLibraryKind($identity, $kind === 'all' ? null : $kind) ?? 'all';
        if ($kind === '') {
            return ['items' => [], 'total' => 0];
        }
        $where = match ($section) {
            'favorites' => 'ur.favorite = 1',
            'rated' => 'ur.rating IS NOT NULL',
            default => 'ps.last_played_at IS NOT NULL',
        };
        // One library is read by where the file comes from; "all" is every root
        // the reader can reach, whatever the files are.
        $where .= ' AND ' . ($kind === 'all' ? $this->access->accessibleRootSql($identity) : LibraryRules::filesSql($kind)) . " AND {$filters[$filter]}";
        $words = [];
        if (trim($query) !== '') {
            [$matches, $words] = LibrarySearch::searchRule(trim($query));
            $where .= " AND {$matches}";
        }
        $from = "FROM media_items mi
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             LEFT JOIN user_ratings ur ON ur.media_item_id = mi.id AND ur.user_id = :rating_user_id
             LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = :playback_user_id";
        $where = "WHERE mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND {$where}";
        $people = ['rating_user_id' => $subjectId, 'playback_user_id' => $subjectId];
        $counted = $this->database->prepare("SELECT COUNT(*) {$from} {$where}");
        Input::bindParams($counted, $people + $words);
        $counted->execute();
        $statement = $this->database->prepare(
            "SELECT mi.id, COALESCE(mo.title, mi.title) AS title,
                    COALESCE(mo.artist, mi.artist) AS artist, mi.media_kind,
                    COALESCE(ps.play_count, 0) AS play_count, ps.last_position_ms, ps.last_played_at,
                    ur.rating, COALESCE(ur.favorite, 0) AS favorite, ur.updated_at,
                    COALESCE(ra.avg_rating, 0) AS avg_rating,
                    COALESCE(ra.rating_count, 0) AS rating_count,
                    COALESCE(mpt.play_count, 0) AS total_play_count
             {$from}
             LEFT JOIN media_play_totals mpt ON mpt.media_item_id = mi.id
             LEFT JOIN " . LibraryRules::RATINGS_SQL . " ra ON ra.media_item_id = mi.id
             {$where}
             ORDER BY {$sorts[$sort]}
             LIMIT :row_limit OFFSET :row_offset"
        );
        Input::bindParams($statement, $people + $words + ($sort === 'random' ? ['random_seed' => $randomSeed] : [])
            + ['row_limit' => $limit, 'row_offset' => ($page - 1) * $limit]);
        $statement->execute();
        return ['items' => $statement->fetchAll(PDO::FETCH_ASSOC), 'total' => (int) $counted->fetchColumn()];
    }

    /** @return array<int, array{id:int,username:string,is_public:bool}> */
    public function profileSearch(Identity $identity, string $query): array
    {
        $this->access->assertPermission($identity, 'can_browse_profiles');
        $query = trim($query);
        if ($query === '' || mb_strlen($query) > 80) {
            return [];
        }
        $isAdministrator = in_array($identity->role, ['admin', 'super_admin'], true);
        $visibility = $isAdministrator ? '' : 'AND (profile_public = 1 OR id = :own_user_id)';
        $statement = $this->database->prepare(
            "SELECT id, username, profile_public FROM users
             WHERE is_active = 1 AND is_guest = 0
               {$visibility}
               AND username LIKE :query
             ORDER BY CASE WHEN username LIKE :prefix THEN 0 ELSE 1 END, username LIMIT 10"
        );
        $escaped = str_replace(['\\', '%', '_'], ['\\\\', '\\%', '\\_'], $query);
        $params = [
            'query' => '%' . $escaped . '%',
            'prefix' => $escaped . '%',
        ];
        if (!$isAdministrator) {
            $params['own_user_id'] = $identity->userId;
        }
        $statement->execute($params);
        return array_map(
            static fn (array $row): array => [
                'id' => (int) $row['id'],
                'username' => (string) $row['username'],
                'is_public' => (bool) $row['profile_public'],
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /** @return array{id:int,username:string,profile_public:bool|int} */
    private function profileSubject(Identity $identity, ?string $username): array
    {
        if ($username === null || trim($username) === '' || strcasecmp($identity->username, trim($username)) === 0) {
            $statement = $this->database->prepare('SELECT profile_public FROM users WHERE id = :id LIMIT 1');
            $statement->execute(['id' => $identity->userId]);
            return [
                'id' => $identity->userId,
                'username' => $identity->username,
                'profile_public' => (bool) $statement->fetchColumn(),
            ];
        }
        $this->access->assertPermission($identity, 'can_browse_profiles');
        if (mb_strlen($username) > 191 || preg_match('~[\x00-\x1F\x7F\\\\/]~u', $username) === 1) {
            throw new CatalogItemNotFoundException('Ten profil nie istnieje albo jest prywatny.');
        }
        $isAdministrator = in_array($identity->role, ['admin', 'super_admin'], true);
        $statement = $this->database->prepare(
            'SELECT id, username, profile_public FROM users
             WHERE username = :username AND is_active = 1 AND is_guest = 0'
             . ($isAdministrator ? '' : ' AND profile_public = 1') . ' LIMIT 1'
        );
        $statement->execute(['username' => $username]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Ten profil nie istnieje albo jest prywatny.');
        }
        return [
            'id' => (int) $row['id'],
            'username' => (string) $row['username'],
            'profile_public' => (bool) $row['profile_public'],
        ];
    }

    public function setProfileVisibility(Identity $identity, array $payload): array
    {
        if ($identity->isGuest) {
            throw new BridgeAuthorizationException('To konto jest wspólne. Jego profilu nie można udostępnić.');
        }
        $isPublic = $payload['is_public'] ?? null;
        if (!is_bool($isPublic)) {
            throw new BridgeRequestException();
        }
        $statement = $this->database->prepare(
            'UPDATE users SET profile_public = :profile_public WHERE id = :user_id AND is_active = 1'
        );
        $statement->execute([
            'profile_public' => $isPublic ? 1 : 0,
            'user_id' => $identity->userId,
        ]);
        if ($statement->rowCount() > 0) {
            $this->trail->audit($identity->userId, 'profile.visibility', 'user', (string) $identity->userId, [
                'public' => $isPublic,
            ]);
        }
        return ['success' => true, 'is_public' => $isPublic];
    }
}
