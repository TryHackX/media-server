<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

final class SessionBridge
{
    private const BOUND_USER_KEY = 'media_bridge_user_id';
    private const CSRF_KEY = 'media_bridge_csrf';
    /** When this session was last written to the database, kept in the session itself. */
    private const SEEN_KEY = 'media_bridge_seen_at';

    /** How often an open session refreshes its row. */
    private const SEEN_INTERVAL_SECONDS = 60;

    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * A session that opens nothing any more is emptied, or the sign-in page and the application would send the browser
     * to each other for ever.
     *
     * @param array<string, mixed> $session
     */
    public function resume(array &$session, string $sessionId, string $userAgent, int $idleSeconds): Identity
    {
        try {
            $identity = $this->authenticate($session);
            $this->assertBound($session, $identity);
            $this->trackSession($session, $identity, $sessionId, $userAgent, $idleSeconds);
        } catch (BridgeAuthenticationException $refused) {
            if (($session['logged_in'] ?? null) === true) {
                self::startAnew($session);
            }
            throw $refused;
        }
        return $identity;
    }

    /**
     * Otherwise the list of open sessions would show, for two weeks, one that nobody can open.
     *
     * @param array<string, mixed> $session
     */
    public function leave(array &$session, string $sessionId): void
    {
        if (($session['logged_in'] ?? null) !== true) {
            return;
        }
        $this->revokeCurrentSession($sessionId, (int) ($session['user_id'] ?? 0));
        $session = array_intersect_key($session, [self::CSRF_KEY => true]);
    }

    /** @param array<string, mixed> $session */
    public function authenticate(array $session): Identity
    {
        [$userId, $username] = self::owner($session);
        $statement = $this->database->prepare(
            'SELECT id, username, role, is_guest, is_active, disabled_at
             FROM users
             WHERE id = :id AND username = :username
             LIMIT 1'
        );
        $statement->execute(['id' => $userId, 'username' => $username]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);

        if (!is_array($row) || !self::flag($row['is_active'] ?? false) || ($row['disabled_at'] ?? null) !== null) {
            throw new BridgeAuthenticationException('Konto jest niedostępne.');
        }

        return Identity::fromDatabaseRow($row);
    }

    /**
     * Whose session it says it is; what that account may do is the database's to say.
     *
     * @param array<string, mixed> $session
     * @return array{0:int,1:string}
     */
    public static function owner(array $session): array
    {
        if (($session['logged_in'] ?? null) !== true) {
            throw new BridgeAuthenticationException('Wymagane jest logowanie.');
        }
        $userId = $session['user_id'] ?? null;
        $username = $session['username'] ?? null;
        if (!is_int($userId) || $userId < 1 || !is_string($username)) {
            throw new BridgeAuthenticationException('Nieprawidłowa sesja.');
        }
        return [$userId, $username];
    }

    /**
     * A signed-in session is one that our own sign-in opened and marked with its account (bindSession).
     *
     * @param array<string, mixed> $session
     */
    public function assertBound(array $session, Identity $identity): void
    {
        if (($session[self::BOUND_USER_KEY] ?? null) !== $identity->userId) {
            throw new BridgeAuthenticationException('Nieprawidłowa sesja.');
        }
    }

    /**
     * Mark a freshly signed-in session with the account it was opened for.
     *
     * @param array<string, mixed> $session
     */
    public function bindSession(array &$session, int $userId): void
    {
        $session[self::BOUND_USER_KEY] = $userId;
    }

    /** @param array<string, mixed> $session */
    public function csrfToken(array &$session): string
    {
        $existing = $session[self::CSRF_KEY] ?? null;
        if (is_string($existing) && preg_match('/\A[A-Za-z0-9_-]{43}\z/D', $existing) === 1) {
            return $existing;
        }

        $token = Encoding::base64Url(random_bytes(32));
        $session[self::CSRF_KEY] = $token;
        return $token;
    }

    /**
     * The token this session already holds, or null — for a session that has been written and released and can no longer
     * be given a new one.
     *
     * @param array<string, mixed> $session
     */
    public function storedCsrfToken(array $session): ?string
    {
        $existing = $session[self::CSRF_KEY] ?? null;
        return is_string($existing) && preg_match('/\A[A-Za-z0-9_-]{43}\z/D', $existing) === 1 ? $existing : null;
    }

    /** @param array<string, mixed> $session */
    public function assertCsrf(array $session, ?string $provided): void
    {
        $expected = $session[self::CSRF_KEY] ?? null;
        if (!is_string($expected) || !is_string($provided) || !hash_equals($expected, $provided)) {
            throw new BridgeCsrfException('Nieprawidłowy token CSRF.');
        }
    }

    /**
     * Record that this session is open, and refuse it if it was closed elsewhere.
     *
     * @param array<string, mixed> $session
     */
    public function trackSession(
        array &$session,
        Identity $identity,
        string $sessionId,
        string $userAgent,
        int $idleSeconds
    ): void {
        if ($sessionId === '') {
            return;
        }
        $hash = hash('sha256', 'session|' . $sessionId, true);
        $statement = $this->database->prepare(
            'SELECT id, user_id, revoked_at, last_seen_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :idle SECOND) AS is_stale
               FROM user_sessions WHERE session_hash = :hash LIMIT 1'
        );
        $statement->bindValue(':idle', $idleSeconds, PDO::PARAM_INT);
        $statement->bindValue(':hash', $hash, PDO::PARAM_LOB);
        $statement->execute();
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        $seenAt = $session[self::SEEN_KEY] ?? null;
        $stale = is_array($row) ? (int) $row['is_stale'] === 1 : is_int($seenAt) && time() - $seenAt > $idleSeconds;

        if ($stale || (is_array($row) && ($row['revoked_at'] !== null || (int) $row['user_id'] !== $identity->userId))) {
            throw new BridgeAuthenticationException('Ta sesja została zamknięta.');
        }
        if (!is_array($row)) {
            $insert = $this->database->prepare(
                'INSERT INTO user_sessions (user_id, session_hash, device_label)
                 VALUES (:user_id, :hash, :label)
                 ON DUPLICATE KEY UPDATE last_seen_at = CURRENT_TIMESTAMP(6)'
            );
            $insert->bindValue(':user_id', $identity->userId, PDO::PARAM_INT);
            $insert->bindValue(':hash', $hash, PDO::PARAM_LOB);
            $insert->bindValue(':label', self::deviceLabel($userAgent, ($session['touch'] ?? false) === true), PDO::PARAM_STR);
            $insert->execute();
            $session[self::SEEN_KEY] = time();
            $this->pruneSessions();
            return;
        }
        if (is_int($seenAt) && time() - $seenAt < self::SEEN_INTERVAL_SECONDS) {
            return;
        }
        $touch = $this->database->prepare(
            'UPDATE user_sessions SET last_seen_at = CURRENT_TIMESTAMP(6) WHERE id = :id'
        );
        $touch->execute(['id' => (int) $row['id']]);
        $session[self::SEEN_KEY] = time();
    }

    /** Close this session's own row on sign-out, so the panel stops listing it. */
    public function revokeCurrentSession(string $sessionId, int $userId): void
    {
        if ($sessionId === '') {
            return;
        }
        $statement = $this->database->prepare(
            'UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6), revoked_by = :actor
              WHERE session_hash = :hash AND revoked_at IS NULL'
        );
        $statement->bindValue(':actor', $userId, PDO::PARAM_INT);
        $statement->bindValue(':hash', hash('sha256', 'session|' . $sessionId, true), PDO::PARAM_LOB);
        $statement->execute();
    }

    /** Close every other session of an account — after its password has changed. */
    public function revokeOtherSessions(string $currentSessionId, int $userId, int $actorId): void
    {
        $sql = 'UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6), revoked_by = :actor
                 WHERE user_id = :user AND revoked_at IS NULL';
        if ($currentSessionId !== '') {
            $sql .= ' AND session_hash <> :keep';
        }
        $statement = $this->database->prepare($sql);
        $statement->bindValue(':actor', $actorId, PDO::PARAM_INT);
        $statement->bindValue(':user', $userId, PDO::PARAM_INT);
        if ($currentSessionId !== '') {
            $statement->bindValue(':keep', hash('sha256', 'session|' . $currentSessionId, true), PDO::PARAM_LOB);
        }
        $statement->execute();
    }

    /** Identifies this session in a listing without revealing what it is. */
    public static function sessionFingerprint(string $sessionId): string
    {
        return $sessionId === '' ? '' : hash('sha256', 'session|' . $sessionId);
    }

    /** A device name somebody will recognise: "Windows · Chrome". */
    public static function deviceLabel(string $agent, bool $touch = false): string
    {
        $system = match (true) {
            (bool) preg_match('/Tizen|Web0S|SMART-?TV|BRAVIA|Google ?TV|Android TV|CrKey|\bAFT[A-Z]/i', $agent) => 'Telewizor',
            (bool) preg_match('/Android/i', $agent) => 'Android',
            (bool) preg_match('/iPhone|iPod/i', $agent) => 'iPhone',
            (bool) preg_match('/iPad/i', $agent) => 'iPad',
            (bool) preg_match('/Windows/i', $agent) => 'Windows',
            (bool) preg_match('/CrOS/', $agent) => 'Chromebook',
            (bool) preg_match('/Mac OS X/i', $agent) => $touch ? 'iPad' : 'macOS',
            (bool) preg_match('/Linux/i', $agent) => 'Linux',
            default => 'Nieznane urządzenie',
        };
        $browser = match (true) {
            $system === 'Telewizor' => '',
            (bool) preg_match('#Edg(A|iOS)?/#', $agent) => 'Edge',
            (bool) preg_match('#OP[RT]/#', $agent) => 'Opera',
            (bool) preg_match('#SamsungBrowser/#', $agent) => 'Samsung Internet',
            (bool) preg_match('#(Firefox|FxiOS)/#', $agent) => 'Firefox',
            (bool) preg_match('#(Chrome|CriOS)/#', $agent) => 'Chrome',
            (bool) preg_match('#Safari/#', $agent) => 'Safari',
            default => '',
        };
        return $browser === '' ? $system : $system . ' · ' . $browser;
    }

    /** @param array<string, mixed> $session */
    private static function startAnew(array &$session): void
    {
        $session = [];
        if (session_status() === PHP_SESSION_ACTIVE && !headers_sent()) {
            session_regenerate_id(true);
        }
    }

    /** Rows for sessions that expired on their own. */
    private function pruneSessions(): void
    {
        if (random_int(1, 50) !== 1) {
            return;
        }
        $this->database->exec(
            'DELETE FROM user_sessions
              WHERE last_seen_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL ' . (SessionStore::MAXIMUM_DAYS + 30) . ' DAY)'
        );
    }

    private static function flag(mixed $value): bool
    {
        return $value === true || $value === 1 || $value === '1';
    }
}

