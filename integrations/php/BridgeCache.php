<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Answers that take a pass over a library to work out, kept in `bridge_cache` for as long as they are good. */
final class BridgeCache
{
    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * An answer that takes a pass over a library to compute and changes only when the catalogue does, kept in
     * `bridge_cache` (migration 053).
     *
     * @param callable(): array<string, mixed> $build
     * @return array<string, mixed>
     */
    public function remembered(string $key, int $seconds, callable $build): array
    {
        $marker = (string) $this->database
            ->query("SELECT COALESCE(MAX(id), 0) FROM catalog_scans WHERE status = 'completed'")
            ->fetchColumn();
        $read = $this->database->prepare(
            'SELECT payload_json FROM bridge_cache
              WHERE cache_key = :cache_key AND marker = :marker
                AND stored_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :seconds SECOND)'
        );
        $read->bindValue(':cache_key', $key, PDO::PARAM_STR);
        $read->bindValue(':marker', $marker, PDO::PARAM_STR);
        $read->bindValue(':seconds', $seconds, PDO::PARAM_INT);
        $read->execute();
        $stored = $read->fetchColumn();
        if (is_string($stored)) {
            $decoded = json_decode($stored, true);
            if (is_array($decoded)) {
                return $decoded;
            }
        }
        $value = $build();
        $this->database->prepare(
            'INSERT INTO bridge_cache (cache_key, marker, payload_json)
             VALUES (:cache_key, :marker, :payload)
             ON DUPLICATE KEY UPDATE marker = VALUES(marker), payload_json = VALUES(payload_json),
                                     stored_at = CURRENT_TIMESTAMP(6)'
        )->execute([
            'cache_key' => $key,
            'marker' => $marker,
            'payload' => json_encode($value, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES),
        ]);
        return $value;
    }
}
