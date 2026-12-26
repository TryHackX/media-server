<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What the service has read of the libraries, and what it could not. */
final class IndexingStatus
{
    private readonly AppSettings $settings;
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->settings = new AppSettings($database);
        $this->trail = new AuditLog($database);
    }

    /** @return array<string, mixed> */
    public function adminOverview(Identity $identity): array
    {
        Access::assertAdmin($identity);
        $users = $this->database->query(
            'SELECT id, username, email, role, is_guest, is_active, disabled_at, permission_group_id,
                    email_verified_at, last_login_at, created_at, updated_at
             FROM users ORDER BY username'
        )->fetchAll(PDO::FETCH_ASSOC);
        return ['users' => $users] + $this->indexingStatus($identity)
            + ['settings' => $this->settings->settingsSnapshot(true), 'schema' => $this->schemaVersions(), 'cache_cleaning' => $this->lastCleaning()];
    }

    /**
     * How the last weekly cleaning of the caches went (maintenance.py writes it), null before the first.
     *
     * @return array{at:string,removed:bool,entries:int,bytes:int,refused:bool}|null
     */
    private function lastCleaning(): ?array
    {
        $last = json_decode($this->settings->storedSetting('cache_cleaning_last', ''), true);
        return is_array($last) ? $last : null;
    }

    /**
     * The newest migration the database has and the newest one this program brings (null when it cannot be read).
     *
     * @return array{database: int, program: int|null}
     */
    private function schemaVersions(): array
    {
        $program = null;
        foreach (@scandir(dirname(__DIR__, 2) . '/migrations') ?: [] as $file) {
            if (preg_match('/^(\d+)_.*\.sql$/D', $file, $match) === 1) {
                $program = max($program ?? 0, (int) $match[1]);
            }
        }
        $database = $this->database->query('SELECT MAX(version) FROM schema_migrations')->fetchColumn();
        return ['database' => (int) $database, 'program' => $program];
    }

    /**
     * How far the indexer has got: what each source holds, the last scans, and what the metadata worker still has to
     * read.
     *
     * @return array{catalog:array<int,array<string,mixed>>,scans:array<int,array<string,mixed>>,metadata:array<string,int>,metadata_failures:array<int,array<string,mixed>>}
     */
    public function indexingStatus(Identity $identity): array
    {
        Access::assertAdmin($identity);
        $catalog = $this->database->query(
            "SELECT mr.slug, mr.display_name, mr.media_kind, mr.filesystem_path, mr.is_enabled,
                    COUNT(mi.id) AS items,
                    SUM(mi.media_kind = 'audio') AS audio,
                    SUM(mi.media_kind = 'video') AS video,
                    SUM(mi.media_kind = 'image') AS images,
                    SUM(mi.media_kind = 'other') AS auxiliary
             FROM media_roots mr
             LEFT JOIN media_items mi ON mi.root_id = mr.id AND mi.deleted_at IS NULL
             GROUP BY mr.id ORDER BY mr.id"
        )->fetchAll(PDO::FETCH_ASSOC);
        $scans = $this->database->query(
            'SELECT cs.id, mr.slug, cs.status, cs.discovered_count, cs.new_count, cs.missing_count, cs.error_count,
                    cs.error_text, cs.started_at, cs.finished_at
             FROM catalog_scans cs INNER JOIN media_roots mr ON mr.id = cs.root_id
             ORDER BY cs.id DESC LIMIT 12'
        )->fetchAll(PDO::FETCH_ASSOC);
        foreach ($scans as &$scan) {
            $scan['notes'] = array_map(self::toldNote(...), array_values(array_filter(explode("\n", (string) $scan['error_text']))));
            unset($scan['error_text']);
        }
        unset($scan);
        // What the metadata worker still has to read. Without this the operator
        // had no way of knowing a scan had queued thousands of files.
        $metadata = ['queued' => 0, 'running' => 0, 'failed' => 0, 'done' => 0];
        foreach ($this->database->query(
            'SELECT status, COUNT(*) AS jobs FROM background_jobs GROUP BY status'
        )->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $status = (string) $row['status'];
            if (array_key_exists($status, $metadata)) {
                $metadata[$status] = (int) $row['jobs'];
            }
        }
        return [
            'catalog' => $catalog,
            'scans' => $scans,
            'metadata' => $metadata,
            'metadata_failures' => $metadata['failed'] > 0 ? $this->metadataFailures() : [],
        ];
    }

    /**
     * The files behind the "failed" counter, one row each, newest first.
     *
     * @return array<int, array<string, mixed>>
     */
    private function metadataFailures(): array
    {
        $rows = $this->database->query(<<<'SQL'
            SELECT f.media_item_id, f.last_id, f.failures, bj.last_error, bj.updated_at AS failed_at,
                   mi.relative_path, mi.media_kind, mi.deleted_at, mr.slug AS root_slug
              FROM (
                  SELECT CAST(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.media_item_id')) AS UNSIGNED) AS media_item_id,
                         MAX(id) AS last_id, SUM(GREATEST(attempts, 1)) AS failures
                    FROM background_jobs
                   WHERE job_type = 'metadata' AND status = 'failed'
                   GROUP BY media_item_id
              ) f
              INNER JOIN background_jobs bj ON bj.id = f.last_id
              LEFT JOIN media_items mi ON mi.id = f.media_item_id
              LEFT JOIN media_roots mr ON mr.id = mi.root_id
             ORDER BY bj.updated_at DESC, bj.id DESC
             LIMIT 50
            SQL)->fetchAll(PDO::FETCH_ASSOC);
        if ($rows === []) {
            return [];
        }
        // Read successfully since? One query for every listed file.
        $later = $this->database->prepare(
            "SELECT id, job_key FROM background_jobs WHERE status = 'done' AND ("
            . implode(' OR ', array_fill(0, count($rows), 'job_key LIKE ?')) . ')'
        );
        $later->execute(array_map(
            static fn (array $row): string => 'metadata:' . (int) $row['media_item_id'] . ':%',
            $rows
        ));
        $readSince = [];
        foreach ($later->fetchAll(PDO::FETCH_ASSOC) as $done) {
            $item = (int) (explode(':', (string) $done['job_key'])[1] ?? 0);
            $readSince[$item] = max($readSince[$item] ?? 0, (int) $done['id']);
        }
        return array_map(static fn (array $row): array => [
            'media_item_id' => (int) $row['media_item_id'],
            'root' => $row['root_slug'] === null ? null : (string) $row['root_slug'],
            'path' => $row['relative_path'] === null ? null : (string) $row['relative_path'],
            'media_kind' => $row['media_kind'] === null ? null : (string) $row['media_kind'],
            'missing' => $row['relative_path'] === null || $row['deleted_at'] !== null,
            'reason' => self::toldNote(mb_substr(trim((string) ($row['last_error'] ?? '')), 0, 500)),
            'failures' => (int) $row['failures'],
            'failed_at' => (string) $row['failed_at'],
            'resolved' => ($readSince[(int) $row['media_item_id']] ?? 0) > (int) $row['last_id'],
        ], $rows);
    }

    /**
     * What the service wrote down about a failure (told.py): a sentence the page can translate and, after a tab, what it
     * is about.
     *
     * @return array{text:string,detail:string}
     */
    public static function toldNote(string $note): array
    {
        [$text, $detail] = explode("\t", $note, 2) + [1 => ''];
        return ['text' => $text, 'detail' => $detail];
    }

    /**
     * Put failed metadata readings back in the queue: one file's, or every one.
     *
     * @return int how many jobs went back to the queue
     */
    public function retryMetadataJobs(Identity $identity, ?int $itemId = null): int
    {
        Access::assertAdmin($identity);
        if ($itemId !== null) {
            $exists = $this->database->prepare('SELECT 1 FROM media_items WHERE id = :id AND deleted_at IS NULL LIMIT 1');
            $exists->execute(['id' => $itemId]);
            if ($exists->fetchColumn() === false) {
                throw new CatalogItemNotFoundException('Plik jest niedostępny.');
            }
        }
        $statement = $this->database->prepare(
            "UPDATE background_jobs bj
               INNER JOIN media_items mi
                       ON mi.id = CAST(JSON_UNQUOTE(JSON_EXTRACT(bj.payload_json, '$.media_item_id')) AS UNSIGNED)
                      AND mi.deleted_at IS NULL
                SET bj.status = 'queued', bj.attempts = 0, bj.available_at = CURRENT_TIMESTAMP(6),
                    bj.leased_until = NULL, bj.last_error = NULL
              WHERE bj.job_type = 'metadata' AND bj.status = 'failed'"
            . ($itemId !== null ? ' AND mi.id = :item_id' : '')
        );
        $statement->execute($itemId !== null ? ['item_id' => $itemId] : []);
        $requeued = $statement->rowCount();
        if ($requeued > 0) {
            $this->trail->audit($identity->userId, 'catalog.metadata_retry', 'media_item',
                $itemId === null ? null : (string) $itemId, ['jobs' => $requeued]);
        }
        return $requeued;
    }
}
