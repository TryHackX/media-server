<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/**
 * One folder, playlist, film or track, handed to somebody who has no account here.
 *
 * Only the hash of a token is kept, so whoever reads the database opens nothing with it, and the database's clock decides
 * when a link is over: PHP's may stand in another time zone.
 */
final class GuestLinks
{
    /** Longest life a link may be given, and the default when none is asked for. */
    private const MAX_TTL_DAYS = 90;
    private const DEFAULT_TTL_DAYS = 7;

    /** Nothing personal travels to a guest: no paths, no owners, no accounts. */
    private const LISTING_LIMIT = 500;

    private const LABEL_LENGTH = 191;
    /** Wrong passwords in a row that close a link: whoever guesses has its address already, and its author can make another. */
    private const WRONG_PASSWORDS = 20;

    /** How many links the author's own list shows, newest first. */
    private const CLOSED_LIMIT = 50;

    private const FILES_SQL = 'SELECT mi.id, COALESCE(mo.title, mi.title) AS title, COALESCE(mo.artist, mi.artist) AS artist, mi.media_kind, mi.duration_ms
               FROM media_items mi
               LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id';

    /** What a visitor is told for every refusal, whatever its reason. */
    private const GONE = 'Ten link wygasł albo nie istnieje.';

    public function __construct(private readonly PDO $database)
    {
    }

    /** The whole feature behind one switch, off until an operator says otherwise. */
    public function enabled(): bool
    {
        $statement = $this->database->prepare(
            "SELECT setting_value FROM app_settings WHERE setting_key = 'guest_links_enabled' LIMIT 1"
        );
        try {
            $statement->execute();
        } catch (\Throwable) {
            return false;
        }
        return (string) $statement->fetchColumn() === '1';
    }

    private function assertEnabled(): void
    {
        if (!$this->enabled()) {
            throw new BridgeAuthorizationException('Linki gościnne są wyłączone na tym serwerze.');
        }
    }

    /**
     * Create a link and return it — this is the only moment the token exists.
     *
     * @param array<string, mixed> $payload
     * @return array{token:string,url:string,expires_at:string,max_downloads:int,label:string}
     */
    public function issue(Identity $identity, array $payload, string $baseUrl): array
    {
        $this->assertEnabled();
        if ($identity->isGuest) {
            throw new BridgeAuthorizationException('Konto gościa nie może udostępniać.');
        }
        $kind = $payload['target_kind'] ?? null;
        if (!in_array($kind, ['directory', 'collection', 'item'], true)) {
            throw new BridgeRequestException();
        }
        $targetId = Input::positiveId($payload['target_id'] ?? null);
        $days = $payload['days'] ?? self::DEFAULT_TTL_DAYS;
        if (!is_int($days) || $days < 1 || $days > self::MAX_TTL_DAYS) {
            throw new BridgeRequestException('Czas ważności musi mieścić się w zakresie 1–90 dni.');
        }
        $maxDownloads = $payload['max_downloads'] ?? 0;
        if (!is_int($maxDownloads) || $maxDownloads < 0 || $maxDownloads > 10000) {
            throw new BridgeRequestException('Limit pobrań musi mieścić się w zakresie 0–10000.');
        }
        $password = $payload['password'] ?? '';
        // In bytes at the top, for bcrypt reads no more of them.
        if (!is_string($password) || ($password !== '' && (mb_strlen($password) < 4 || strlen($password) > 72))) {
            throw new BridgeRequestException('Hasło linku musi mieć od 4 do 72 znaków.');
        }
        // Checked as the author, now, rather than when a guest arrives: a link to something you cannot reach should
        // fail while you are still looking at the button, not silently a week later in somebody else's browser.
        $label = mb_substr($this->assertTarget($identity, $kind, $targetId), 0, self::LABEL_LENGTH);

        $token = Encoding::base64Url(random_bytes(24));
        $statement = $this->database->prepare(
            'INSERT INTO guest_links (token_hash, created_by, target_kind, target_id, label, password_hash,
                                      max_downloads, expires_at)
             VALUES (:hash, :author, :kind, :target, :label, :password_hash, :max_downloads,
                     DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL :days DAY))'
        );
        $statement->bindValue(':hash', self::keyHash($token, $kind === 'item' || $password !== ''), PDO::PARAM_LOB);
        $statement->bindValue(':author', $identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':kind', $kind, PDO::PARAM_STR);
        $statement->bindValue(':target', $targetId, PDO::PARAM_INT);
        $statement->bindValue(':label', $label, PDO::PARAM_STR);
        $statement->bindValue(':password_hash', $password === '' ? null : password_hash($password, PASSWORD_BCRYPT), $password === '' ? PDO::PARAM_NULL : PDO::PARAM_STR);
        $statement->bindValue(':max_downloads', $maxDownloads, PDO::PARAM_INT);
        $statement->bindValue(':days', $days, PDO::PARAM_INT);
        $statement->execute();

        $row = $this->database->prepare('SELECT expires_at FROM guest_links WHERE id = :id');
        $row->execute(['id' => (int) $this->database->lastInsertId()]);
        return [
            'token' => $token,
            // Behind the "#" the key is sent to nobody and stands in no web server's log.
            'url' => rtrim($baseUrl, '/') . '/guest/#' . $token,
            'expires_at' => (string) $row->fetchColumn(),
            'max_downloads' => $maxDownloads,
            'label' => $label,
        ];
    }

    /**
     * Links this account has handed out, newest first, and how many there are.
     *
     * @return array{links: array<int, array<string, mixed>>, total: int, limit: int}
     */
    public function mine(Identity $identity): array
    {
        $count = $this->database->prepare('SELECT COUNT(*) FROM guest_links WHERE created_by = :author');
        $count->execute(['author' => $identity->userId]);
        // Every link that still opens something, whatever its age: one that cannot be seen cannot be withdrawn.
        $statement = $this->database->prepare(
            '(SELECT * FROM guest_links WHERE created_by = :author AND revoked_at IS NULL AND expires_at > CURRENT_TIMESTAMP(6)
               ORDER BY created_at DESC, id DESC LIMIT 1000000)
             UNION ALL
             (SELECT * FROM guest_links WHERE created_by = :same_author AND (revoked_at IS NOT NULL OR expires_at <= CURRENT_TIMESTAMP(6))
               ORDER BY created_at DESC, id DESC LIMIT ' . self::CLOSED_LIMIT . ')'
        );
        $statement->execute(['author' => $identity->userId, 'same_author' => $identity->userId]);
        $links = array_map(self::row(...), $statement->fetchAll(PDO::FETCH_ASSOC));
        return ['links' => $links, 'total' => (int) $count->fetchColumn(), 'limit' => self::CLOSED_LIMIT];
    }

    /**
     * What everybody in the house has handed out, newest first, a page at a time.
     *
     * @return array{links: list<array<string, mixed>>, total: int}
     */
    public function everybodys(bool $open, int $page, int $limit): array
    {
        $from = 'FROM guest_links g INNER JOIN users u ON u.id = g.created_by'
            . ($open ? ' WHERE g.revoked_at IS NULL AND g.expires_at > CURRENT_TIMESTAMP(6)' : '');
        $statement = $this->database->prepare("SELECT g.*, u.username {$from} ORDER BY g.created_at DESC, g.id DESC LIMIT :row_limit OFFSET :row_offset");
        Input::bindParams($statement, ['row_limit' => $limit, 'row_offset' => ($page - 1) * $limit]);
        $statement->execute();
        return [
            'links' => array_map(static fn (array $row): array => self::row($row) + ['username' => (string) $row['username']], $statement->fetchAll(PDO::FETCH_ASSOC)),
            'total' => (int) $this->database->query("SELECT COUNT(*) {$from}")->fetchColumn(),
        ];
    }

    /** @param array<string, mixed> $row */
    private static function row(array $row): array
    {
        return [
            'id' => (int) $row['id'],
            'target_kind' => (string) $row['target_kind'],
            'target_id' => (int) $row['target_id'],
            'label' => (string) $row['label'],
            'has_password' => $row['password_hash'] !== null,
            'max_downloads' => (int) $row['max_downloads'],
            'downloads_used' => (int) $row['downloads_used'],
            'expires_at' => (string) $row['expires_at'],
            'last_used_at' => $row['last_used_at'] === null ? null : (string) $row['last_used_at'],
            'revoked_at' => $row['revoked_at'] === null ? null : (string) $row['revoked_at'],
            'created_at' => (string) $row['created_at'],
        ];
    }

    public function countOpen(int $userId): int
    {
        $statement = $this->database->prepare(
            'SELECT COUNT(*) FROM guest_links WHERE created_by = :author AND revoked_at IS NULL AND expires_at > CURRENT_TIMESTAMP(6)'
        );
        $statement->execute(['author' => $userId]);
        return (int) $statement->fetchColumn();
    }

    /** Kept as rows, so that the list still shows what happened. */
    public function revoke(Identity $identity, array $payload): array
    {
        $all = ($payload['all'] ?? false) === true;
        $id = $payload['link_id'] ?? null;
        if (!$all && (!is_int($id) || $id < 1)) {
            throw new BridgeRequestException();
        }
        $statement = $this->database->prepare(
            'UPDATE guest_links SET revoked_at = CURRENT_TIMESTAMP(6)
              WHERE created_by = :author AND revoked_at IS NULL' . ($all ? '' : ' AND id = :id')
        );
        $statement->execute(['author' => $identity->userId] + ($all ? [] : ['id' => $id]));
        return ['success' => true, 'revoked' => $statement->rowCount()];
    }

    /** Closes a link of anybody in the house, and says whose it was. */
    public function close(int $id): string
    {
        $owner = $this->database->prepare('SELECT u.username FROM guest_links g INNER JOIN users u ON u.id = g.created_by WHERE g.id = :id');
        $owner->execute(['id' => $id]);
        $username = $owner->fetchColumn();
        if (!is_string($username)) {
            throw new CatalogItemNotFoundException('Tego linku już nie ma.');
        }
        $this->database->prepare('UPDATE guest_links SET revoked_at = CURRENT_TIMESTAMP(6) WHERE id = :id AND revoked_at IS NULL')->execute(['id' => $id]);
        return $username;
    }

    /**
     * What a visitor sees: the name, what is on the list, and what is left. Who opened a link with its password is given a
     * `pass` to show with every file, so the password is asked for once.
     *
     * @return array<string, mixed>
     */
    public function open(string $token, ?string $password = null): array
    {
        [$link, $identity] = $this->resolve($token);
        if ($link['password_hash'] !== null) {
            $this->checkPassword($link, $password ?? '');
        }
        ['items' => $items, 'total' => $total] = $this->listing($link, $identity, self::LISTING_LIMIT);
        return [
            'label' => (string) $link['label'],
            'target_kind' => (string) $link['target_kind'],
            'expires_at' => (string) $link['expires_at'],
            'max_downloads' => (int) $link['max_downloads'],
            'downloads_used' => (int) $link['downloads_used'],
            'items' => $items,
            // The listing stops at LISTING_LIMIT; a visitor is told how much
            // more there is instead of taking five hundred for everything.
            'total' => $total,
            'truncated' => $total > count($items),
        ] + ($link['password_hash'] === null ? [] : ['pass' => self::pass($token, $link)]);
    }

    /** @param array<string, mixed> $link */
    private function checkPassword(array $link, string $password): void
    {
        if ($password === '') {
            throw new BridgeAuthenticationException('Ten link jest chroniony hasłem.');
        }
        if (password_verify($password, (string) $link['password_hash'])) {
            if ((int) $link['wrong_passwords'] > 0) {
                $this->database->prepare('UPDATE guest_links SET wrong_passwords = 0 WHERE id = :id')->execute(['id' => (int) $link['id']]);
            }
            return;
        }
        $this->database->prepare(
            'UPDATE guest_links SET revoked_at = IF(wrong_passwords >= ' . (self::WRONG_PASSWORDS - 1) . ', CURRENT_TIMESTAMP(6), revoked_at),
                    wrong_passwords = LEAST(wrong_passwords + 1, ' . self::WRONG_PASSWORDS . ')
              WHERE id = :id'
        )->execute(['id' => (int) $link['id']]);
        throw new BridgeAuthenticationException('To nie jest hasło do tego linku.');
    }

    /** Known only to who has the key and was let in: the kept hash of the password is in no answer. */
    private static function pass(string $token, array $link): string
    {
        return Encoding::base64Url(hash('sha256', "guest-pass|{$token}|{$link['password_hash']}", true));
    }

    /**
     * A transfer for one item of the link, as the link's author.
     *
     * @return array<string, mixed>
     */
    public function transfer(
        string $token,
        int $mediaItemId,
        bool $inline,
        CatalogTransferGateway $gateway,
        ?string $pass = null
    ): array {
        [$link, $identity] = $this->resolve($token);
        if ($link['password_hash'] !== null && !hash_equals(self::pass($token, $link), $pass ?? '')) {
            throw new BridgeAuthenticationException('Ten link jest chroniony hasłem.');
        }
        // The rights are the author's; the places among those who listen at once are the guests' own.
        $subject = 'link:' . $link['id'];
        // Asked of the target itself, through the same rules as the listing, rather than looked up in the first page
        // of it: a file past the listing's limit is still part of what was shared.
        if ($this->listing($link, $identity, 1, $mediaItemId)['items'] === []) {
            throw new CatalogItemNotFoundException('Ten plik nie należy do udostępnienia.');
        }
        if (!$inline) {
            // `max_downloads` is how many downloads the link allows, and **zero means none** — a link handed out for
            // listening should not quietly double as a way to take the files away.
            $claim = $this->database->prepare(
                'UPDATE guest_links
                    SET downloads_used = downloads_used + 1, last_used_at = CURRENT_TIMESTAMP(6)
                  WHERE id = :id AND downloads_used < max_downloads'
            );
            $claim->execute(['id' => (int) $link['id']]);
            if ($claim->rowCount() !== 1) {
                throw new BridgeAuthorizationException('Ten link nie pozwala na pobieranie.');
            }
            try {
                return $gateway->file($identity, $mediaItemId, false, $subject);
            } catch (\Throwable $error) {
                // No token, no download: the claimed slot goes back.
                $this->database->prepare(
                    'UPDATE guest_links SET downloads_used = GREATEST(downloads_used - 1, 0) WHERE id = :id'
                )->execute(['id' => (int) $link['id']]);
                throw $error;
            }
        }
        $transfer = $gateway->file($identity, $mediaItemId, true, $subject);
        $this->database->prepare(
            'UPDATE guest_links SET last_used_at = CURRENT_TIMESTAMP(6) WHERE id = :id'
        )->execute(['id' => (int) $link['id']]);
        return $transfer;
    }

    /**
     * What is kept of a key. A link that a program before 1.7.0 would misread (to that one an `item` is a folder with the
     * same number, and a password is nothing) is kept under another hash, so after a return to such a program it opens nothing.
     */
    private static function keyHash(string $token, bool $later): string
    {
        return hash('sha256', ($later ? 'guest-2|' : 'guest|') . $token, true);
    }

    /**
     * Token to link and author, or a refusal that says nothing useful.
     *
     * @return array{0: array<string, mixed>, 1: Identity}
     */
    private function resolve(string $token): array
    {
        $this->assertEnabled();
        if (preg_match('/^[A-Za-z0-9_-]{16,64}$/D', $token) !== 1) {
            throw new CatalogItemNotFoundException(self::GONE);
        }
        // Expiry is decided in the database, not in PHP.
        $statement = $this->database->prepare(
            'SELECT g.*, u.id AS author_id, u.username, u.role, u.is_guest, u.is_active, u.disabled_at
               FROM guest_links g
               INNER JOIN users u ON u.id = g.created_by
              WHERE g.token_hash IN (:hash, :later_hash)
                AND g.revoked_at IS NULL
                AND g.expires_at > CURRENT_TIMESTAMP(6)
              LIMIT 1'
        );
        $statement->bindValue(':hash', self::keyHash($token, false), PDO::PARAM_LOB);
        $statement->bindValue(':later_hash', self::keyHash($token, true), PDO::PARAM_LOB);
        $statement->execute();
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row) || (int) $row['is_active'] !== 1 || $row['disabled_at'] !== null) {
            throw new CatalogItemNotFoundException(self::GONE);
        }
        $identity = new Identity(
            (int) $row['author_id'],
            (string) $row['username'],
            (string) $row['role'],
            (int) $row['is_guest'] === 1
        );
        // What made the link legal when it was issued has to still hold: an author who may no longer share, or who is
        // now a guest account, has no links.
        try {
            if ($identity->isGuest) {
                throw new BridgeAuthorizationException('Konto gościa nie może udostępniać.');
            }
            (new Access($this->database))->assertCanShare($identity);
        } catch (BridgeAuthorizationException) {
            throw new CatalogItemNotFoundException(self::GONE);
        }
        return [$row, $identity];
    }

    /**
     * The files behind the link as its author may see them now, as titles and durations and nothing else, plus how many
     * there are in all.
     *
     * @param array<string, mixed> $link
     * @return array{items: array<int, array{id:int,title:string,artist:string|null,media_kind:string,duration_ms:int}>, total: int}
     */
    private function listing(array $link, Identity $identity, int $limit, ?int $onlyItem = null): array
    {
        try {
            $target = (int) $link['target_id'];
            if ((string) $link['target_kind'] === 'collection') {
                ['items' => $rows, 'total' => $total] = (new Collections($this->database))->guestCollection($identity, $target, $limit, $onlyItem);
            } elseif ((string) $link['target_kind'] === 'item') {
                $rows = $onlyItem === null || $onlyItem === $target ? [$this->file($identity, $target)] : [];
                $total = count($rows);
            } else {
                [$rows, $total] = $this->folderListing($identity, $target, $limit, $onlyItem);
            }
        } catch (BridgeAuthorizationException | CatalogItemNotFoundException) {
            throw new CatalogItemNotFoundException(self::GONE);
        }
        return [
            'items' => array_map(static fn (array $row): array => [
                'id' => (int) $row['id'],
                'title' => (string) $row['title'],
                'artist' => $row['artist'] === null ? null : (string) $row['artist'],
                'media_kind' => (string) $row['media_kind'],
                'duration_ms' => (int) ($row['duration_ms'] ?? 0),
            ], $rows),
            'total' => $total,
        ];
    }

    /**
     * One film or track, while its author can still reach it.
     *
     * @return array<string, mixed>
     */
    private function file(Identity $identity, int $itemId): array
    {
        (new Access($this->database))->assertItem($identity, $itemId, ['audio', 'video']);
        $statement = $this->database->prepare(self::FILES_SQL . ' WHERE mi.id = :id');
        $statement->execute(['id' => $itemId]);
        return $statement->fetch(PDO::FETCH_ASSOC);
    }

    /**
     * A shared folder's playable files, after checking the folder is still there and still in a library its author can
     * reach.
     *
     * @return array{0: list<array<string, mixed>>, 1: int}
     */
    private function folderListing(Identity $identity, int $directoryId, int $limit, ?int $onlyItem): array
    {
        $folder = $this->database->prepare(
            'SELECT md.root_id, md.path_hash, md.relative_path, mr.media_kind
               FROM media_directories md
               INNER JOIN media_roots mr ON mr.id = md.root_id AND mr.is_enabled = 1
              WHERE md.id = :id AND md.deleted_at IS NULL LIMIT 1'
        );
        $folder->execute(['id' => $directoryId]);
        $row = $folder->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row) || !in_array((string) $row['media_kind'], ['music', 'movies'], true)) {
            throw new CatalogItemNotFoundException(self::GONE);
        }
        (new Access($this->database))->assertLibraryAccess($identity, (string) $row['media_kind']);

        // One condition for the folder and everything under it: joined with OR to the folder's own, neither index would be used.
        $isRoot = (string) $row['relative_path'] === '';
        $pattern = str_replace(['\\', '%', '_'], ['\\\\', '\\%', '\\_'], (string) $row['relative_path']) . '/%';
        $scope = 'mi.root_id = :root_id AND '
            . ($isRoot
                ? 'mi.directory_hash = :path_hash'
                : "mi.relative_path LIKE :path_prefix ESCAPE '\\\\'"
                    . " AND mi.relative_path COLLATE utf8mb4_bin LIKE :path_exact ESCAPE '\\\\'")
            . " AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                    AND mi.media_kind IN ('audio', 'video')"
            . ($onlyItem !== null ? ' AND mi.id = :only_item' : '');
        $bind = static function (\PDOStatement $statement) use ($row, $isRoot, $pattern, $onlyItem): void {
            $statement->bindValue(':root_id', (int) $row['root_id'], PDO::PARAM_INT);
            if ($isRoot) {
                $statement->bindValue(':path_hash', (string) $row['path_hash'], PDO::PARAM_LOB);
            } else {
                $statement->bindValue(':path_prefix', $pattern, PDO::PARAM_STR);
                $statement->bindValue(':path_exact', $pattern, PDO::PARAM_STR);
            }
            if ($onlyItem !== null) {
                $statement->bindValue(':only_item', $onlyItem, PDO::PARAM_INT);
            }
        };
        $statement = $this->database->prepare(
            self::FILES_SQL . "
              WHERE {$scope}
              ORDER BY mi.relative_path, mi.id
              LIMIT :row_limit"
        );
        $bind($statement);
        $statement->bindValue(':row_limit', max(1, $limit), PDO::PARAM_INT);
        $statement->execute();
        $rows = $statement->fetchAll(PDO::FETCH_ASSOC);
        if ($onlyItem !== null) {
            return [$rows, count($rows)];
        }
        $count = $this->database->prepare("SELECT COUNT(*) FROM media_items mi WHERE {$scope}");
        $bind($count);
        $count->execute();
        return [$rows, (int) $count->fetchColumn()];
    }

    /** The name of the target, which must exist and belong to (or be readable by) the author. */
    private function assertTarget(Identity $identity, string $kind, int $targetId): string
    {
        if ($kind === 'item') {
            return (string) $this->file($identity, $targetId)['title'];
        }
        if ($kind === 'collection') {
            $statement = $this->database->prepare(
                'SELECT name, media_kind FROM user_collections
                  WHERE id = :id AND (user_id = :author OR is_shared = 1) LIMIT 1'
            );
            $statement->execute(['id' => $targetId, 'author' => $identity->userId]);
            $row = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($row)) {
                throw new CatalogItemNotFoundException('Playlista nie istnieje.');
            }
            // Read once the way every visit will read it (guestCollection): the library, and for somebody else's list
            // the right to browse other people's.
            (new Collections($this->database))->guestCollection($identity, $targetId, 1);
            return (string) $row['name'];
        }
        $statement = $this->database->prepare(
            'SELECT md.name, md.relative_path, mr.media_kind FROM media_directories md
               INNER JOIN media_roots mr ON mr.id = md.root_id AND mr.is_enabled = 1
              WHERE md.id = :id AND md.deleted_at IS NULL LIMIT 1'
        );
        $statement->execute(['id' => $targetId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Folder nie istnieje.');
        }
        // A link shows what lies in the folder itself, and at the top of a library that is next to nothing.
        if ($row['relative_path'] === '') {
            throw new BridgeRequestException('Całej biblioteki nie da się udostępnić linkiem. Wybierz folder albo playlistę.');
        }
        // A root declares itself 'music' or 'movies' (or 'mixed', which no
        // library right covers and which therefore cannot be handed to a guest).
        $rootKind = (string) $row['media_kind'];
        if (!in_array($rootKind, ['music', 'movies'], true)) {
            throw new BridgeRequestException('Tego katalogu nie można udostępnić linkiem.');
        }
        (new Access($this->database))->assertLibraryAccess($identity, $rootKind);
        return (string) $row['name'];
    }
}
