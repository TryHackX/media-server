<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The sessions of an account that are open, and closing them. */
final class Sessions
{
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->trail = new AuditLog($database);
    }

    /**
     * Sessions that are open right now.
     *
     * @return array<int, array<string, mixed>>
     */
    public function activeSessions(
        Identity $identity,
        ?int $userId,
        string $currentFingerprint,
        int $lifetimeSeconds
    ): array {
        $isAdmin = $identity->isOperator();
        $subject = $isAdmin ? $userId : $identity->userId;
        $sql =
            'SELECT LOWER(HEX(us.session_hash)) AS fingerprint, us.user_id, u.username,
                    us.device_label, us.created_at, us.last_seen_at
               FROM user_sessions us
               INNER JOIN users u ON u.id = us.user_id
              WHERE us.revoked_at IS NULL
                AND us.last_seen_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :lifetime SECOND)';
        $params = ['lifetime' => $lifetimeSeconds];
        if ($subject !== null) {
            $sql .= ' AND us.user_id = :subject';
            $params['subject'] = $subject;
        }
        if ($identity->isGuest) {
            $sql .= ' AND us.session_hash = UNHEX(:current)';
            $params['current'] = $currentFingerprint;
        }
        $sql .= ' ORDER BY us.last_seen_at DESC LIMIT 100';
        $statement = $this->database->prepare($sql);
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
        $statement->execute();
        return array_map(static fn (array $row): array => [
            'fingerprint' => (string) $row['fingerprint'],
            'user_id' => (int) $row['user_id'],
            'username' => (string) $row['username'],
            'device_label' => (string) ($row['device_label'] ?? ''),
            'is_current' => $currentFingerprint !== '' && hash_equals($currentFingerprint, (string) $row['fingerprint']),
            'created_at' => (string) $row['created_at'],
            'last_seen_at' => (string) $row['last_seen_at'],
        ], $statement->fetchAll(PDO::FETCH_ASSOC));
    }

    /**
     * Close one session, or every session but the one asking.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,closed:int}
     */
    public function revokeSessions(Identity $identity, array $payload): array
    {
        $fingerprint = Input::optionalText($payload['fingerprint'] ?? null, 64);
        $keep = Input::optionalText($payload['keep_fingerprint'] ?? null, 64);
        $all = ($payload['others'] ?? false) === true;
        if (($fingerprint === null && !$all) || ($fingerprint !== null && $all)) {
            throw new BridgeRequestException();
        }
        if ($identity->isGuest && $fingerprint !== $keep) {
            throw new BridgeAuthorizationException('To konto jest wspólne. Pozostałe sesje zamyka administrator.');
        }
        foreach ([$fingerprint, $keep] as $value) {
            if ($value !== null && preg_match('/^[0-9a-f]{64}$/D', $value) !== 1) {
                throw new BridgeRequestException();
            }
        }
        $isAdmin = $identity->isOperator();
        $sql = 'UPDATE user_sessions
                   SET revoked_at = CURRENT_TIMESTAMP(6), revoked_by = :actor
                 WHERE revoked_at IS NULL';
        $params = ['actor' => $identity->userId];
        if ($fingerprint !== null) {
            // Whose session this is decides whether it may be closed, and is what the audit entry names.
            $owner = $this->database->prepare(
                'SELECT us.user_id FROM user_sessions us
                  WHERE us.session_hash = UNHEX(:fingerprint) AND us.revoked_at IS NULL LIMIT 1'
            );
            $owner->execute(['fingerprint' => $fingerprint]);
            $subject = $owner->fetchColumn();
            if ($subject === false || (!$isAdmin && (int) $subject !== $identity->userId)) {
                // Unknown, already closed, or somebody else's: nothing to close,
                // and no word on which of the three it was.
                return ['success' => true, 'closed' => 0];
            }
            $subject = (int) $subject;
            $sql .= ' AND session_hash = UNHEX(:fingerprint)';
            $params['fingerprint'] = $fingerprint;
        } else {
            // "Everywhere else" is about one account — the caller's own, or the
            // one an administrator named.
            $subject = $isAdmin && isset($payload['user_id'])
                ? Input::positiveId($payload['user_id'])
                : $identity->userId;
            if ($keep !== null) {
                $sql .= ' AND session_hash <> UNHEX(:keep)';
                $params['keep'] = $keep;
            }
        }
        if ($subject !== $identity->userId) {
            $this->assertSessionsManageable($identity, $subject);
        }
        $sql .= ' AND user_id = :subject';
        $params['subject'] = $subject;
        $statement = $this->database->prepare($sql);
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
        $statement->execute();
        $closed = $statement->rowCount();
        if ($closed > 0) {
            $this->trail->audit($identity->userId, 'session.revoke', 'user', (string) $subject, [
                'closed' => $closed,
                'scope' => $fingerprint !== null ? 'one' : 'others',
            ]);
        }
        return ['success' => true, 'closed' => $closed];
    }

    /** Another account's sessions: an administrator's business, and an administrator's own only a superadministrator's. */
    private function assertSessionsManageable(Identity $identity, int $userId): void
    {
        Access::assertAdmin($identity);
        $statement = $this->database->prepare('SELECT role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $role = $statement->fetchColumn();
        if (is_string($role) && in_array($role, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może zamykać sesje administratorów.');
        }
    }
}
