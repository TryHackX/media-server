<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The trail of who did what to what, and when. */
final class AuditLog
{
    /** How long the audit trail is kept; older entries are pruned as new ones arrive. */
    private const RETENTION_DAYS = 365;

    public function __construct(private readonly PDO $database)
    {
    }

    /** @param array<string, mixed>|null $details */
    public function audit(?int $actor, string $action, string $targetType, ?string $targetId, ?array $details = null): void
    {
        $statement = $this->database->prepare(
            'INSERT INTO audit_log (actor_user_id, action, target_type, target_id, details_json)
             VALUES (:actor, :action, :target_type, :target_id, :details)'
        );
        $statement->execute([
            'actor' => $actor,
            'action' => $action,
            'target_type' => $targetType,
            'target_id' => $targetId,
            'details' => $details === null ? null : json_encode($details, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
        ]);
        // Occasional pruning keeps the trail from growing for ever without a scheduled job — the same trick
        // download_events uses.
        if (random_int(1, 200) === 1) {
            $this->database->prepare(
                'DELETE FROM audit_log WHERE created_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :days DAY)'
            )->execute(['days' => self::RETENTION_DAYS]);
        }
    }

    /**
     * The audit trail, page by page: who did what, to what, and when.
     *
     * @return array<string, mixed>
     */
    public function activityLog(
        Identity $identity,
        string $action = '',
        ?int $actorId = null,
        int $page = 1,
        int $limit = 25
    ): array {
        Access::assertAdmin($identity);
        if ($page < 1 || $page > 10000 || $limit < 1 || $limit > 100) {
            throw new BridgeRequestException();
        }
        if ($action !== '' && preg_match('/^[a-z_]+\.[a-z_]+$/D', $action) !== 1) {
            throw new BridgeRequestException();
        }
        $where = [];
        $params = [];
        if ($action !== '') {
            $where[] = 'al.action = :action';
            $params['action'] = $action;
        }
        if ($actorId !== null) {
            if ($actorId < 1) {
                throw new BridgeRequestException();
            }
            $where[] = 'al.actor_user_id = :actor_id';
            $params['actor_id'] = $actorId;
        }
        $filter = $where === [] ? '' : ' WHERE ' . implode(' AND ', $where);
        $statement = $this->database->prepare(
            'SELECT al.id, al.actor_user_id, u.username AS actor_name, al.action, al.target_type,
                    al.target_id, al.details_json, al.created_at
             FROM audit_log al
             LEFT JOIN users u ON u.id = al.actor_user_id' . $filter .
            ' ORDER BY al.id DESC
              LIMIT :row_limit OFFSET :row_offset'
        );
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
        $statement->bindValue(':row_limit', $limit + 1, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', ($page - 1) * $limit, PDO::PARAM_INT);
        $statement->execute();
        $rows = $statement->fetchAll(PDO::FETCH_ASSOC);
        $hasMore = count($rows) > $limit;
        if ($hasMore) {
            array_pop($rows);
        }
        $counted = $this->database->prepare(
            'SELECT COUNT(*) FROM audit_log al' . $filter
        );
        foreach ($params as $key => $value) {
            $counted->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
        $counted->execute();
        return [
            'entries' => array_map(static function (array $row): array {
                $details = $row['details_json'] === null
                    ? null
                    : json_decode((string) $row['details_json'], true);
                return [
                    'id' => (int) $row['id'],
                    'actor_id' => $row['actor_user_id'] === null ? null : (int) $row['actor_user_id'],
                    // Null once the account is gone: the entry stays, the name does not.
                    'actor_name' => is_string($row['actor_name']) ? $row['actor_name'] : null,
                    'action' => (string) $row['action'],
                    'target_type' => (string) $row['target_type'],
                    'target_id' => $row['target_id'] === null ? null : (string) $row['target_id'],
                    'details' => is_array($details) ? $details : null,
                    'created_at' => (string) $row['created_at'],
                ];
            }, $rows),
            'page' => $page,
            'has_more' => $hasMore,
            'total' => (int) $counted->fetchColumn(),
            'actions' => array_map(
                static fn (array $row): array => ['value' => (string) $row['action'], 'count' => (int) $row['entries']],
                $this->database->query(
                    'SELECT action, COUNT(*) AS entries FROM audit_log GROUP BY action ORDER BY entries DESC'
                )->fetchAll(PDO::FETCH_ASSOC)
            ),
            'retention_days' => self::RETENTION_DAYS,
        ];
    }
}
