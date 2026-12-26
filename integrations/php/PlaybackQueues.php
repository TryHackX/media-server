<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What each device of an account is playing, so that another one can take it over. */
final class PlaybackQueues
{
    /** How long a device nobody is signed in on stays listed as "recent". */
    private const RECENT_DEVICE_DAYS = 7;

    private readonly Access $access;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
    }

    /**
     * Every device of this account and what it was playing.
     *
     * @return array<int, array<string, mixed>>
     */
    public function playbackQueues(Identity $identity, string $deviceId, int $lifetimeSeconds): array
    {
        if ($identity->isGuest) {
            return [];
        }
        $statement = $this->database->prepare(
            "SELECT pq.device_id, pq.device_label, pq.source_json, pq.queue_offset, pq.queue_total,
                    pq.media_item_id, pq.position_ms, pq.is_playing, pq.repeat_mode, pq.context,
                    pq.updated_at,
                    CASE
                      WHEN us.id IS NULL THEN 'unknown'
                      WHEN us.revoked_at IS NOT NULL THEN 'closed'
                      WHEN us.last_seen_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :lifetime SECOND) THEN 'open'
                      ELSE 'idle'
                    END AS session_state,
                    pq.updated_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL " . self::RECENT_DEVICE_DAYS . " DAY) AS is_recent,
                    COALESCE(mo.title, mi.title) AS track_title,
                    COALESCE(mo.artist, mi.artist) AS track_artist,
                    mi.duration_ms AS track_duration_ms,
                    mr.media_kind AS track_root_kind
               FROM playback_queues pq
               LEFT JOIN user_sessions us ON us.session_hash = pq.session_hash AND us.user_id = pq.user_id
               LEFT JOIN media_items mi ON mi.id = pq.media_item_id AND mi.deleted_at IS NULL
               LEFT JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
               LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
              WHERE pq.user_id = :user_id
              ORDER BY pq.updated_at DESC
              LIMIT 24"
        );
        $statement->bindValue(':user_id', $identity->userId, PDO::PARAM_INT);
        $statement->bindValue(':lifetime', $lifetimeSeconds, PDO::PARAM_INT);
        $statement->execute();
        return array_map(
            fn (array $row): array => self::publicPlaybackQueue($this->reachableQueueRow($identity, $row), $deviceId),
            self::visibleQueueDevices($statement->fetchAll(PDO::FETCH_ASSOC), $deviceId)
        );
    }

    /**
     * Which stored queues the device list shows, from newest to oldest rows.
     *
     * @param array<int, array<string, mixed>> $rows
     * @return array<int, array<string, mixed>>
     */
    public static function visibleQueueDevices(array $rows, string $deviceId): array
    {
        $kept = [];
        foreach ($rows as $row) {
            $own = $deviceId !== '' && (string) $row['device_id'] === $deviceId;
            $state = (string) ($row['session_state'] ?? 'unknown');
            if (!$own && $state === 'closed') {
                continue;
            }
            $row['is_live'] = $own || $state === 'open';
            if (!$row['is_live'] && (int) ($row['is_recent'] ?? 0) !== 1) {
                continue;
            }
            $kept[] = $row;
        }
        // Another live device's name wins over every idle row of that name, even a newer one (a paused player stops
        // saving, its session does not): that is most likely the same browser under a new id.
        $taken = [];
        foreach ($kept as $row) {
            if ($row['is_live'] && (string) $row['device_id'] !== $deviceId) {
                $taken[trim((string) ($row['device_label'] ?? ''))] = true;
            }
        }
        $visible = [];
        foreach ($kept as $row) {
            $label = trim((string) ($row['device_label'] ?? ''));
            if (!$row['is_live'] && $label !== '') {
                if (isset($taken[$label])) {
                    continue;
                }
                $taken[$label] = true;
            }
            $visible[] = $row;
        }
        return $visible;
    }

    /**
     * Drop another device's stored queue from the list ("Zapomnij").
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,forgotten:bool}
     */
    public function forgetPlaybackQueue(Identity $identity, array $payload): array
    {
        $deviceId = self::deviceIdentifier($payload['device_id'] ?? null);
        $forget = self::deviceIdentifier($payload['forget_device_id'] ?? null);
        if ($identity->isGuest || $deviceId === $forget) {
            throw new BridgeRequestException('Nie można zapomnieć urządzenia, na którym jesteś.');
        }
        $statement = $this->database->prepare(
            'DELETE FROM playback_queues WHERE user_id = :user_id AND device_id = :device_id'
        );
        $statement->execute(['user_id' => $identity->userId, 'device_id' => $forget]);
        return ['success' => true, 'forgotten' => $statement->rowCount() > 0];
    }

    /**
     * A stored queue row with the track blanked out when the account can no longer reach its library.
     *
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private function reachableQueueRow(Identity $identity, array $row): array
    {
        if ($row['media_item_id'] === null) {
            return $row;
        }
        // The listing joins the root in; the claim reads the bare row.
        $reachable = array_key_exists('track_root_kind', $row)
            ? is_string($row['track_root_kind']) && $this->access->rootAccessible($identity, $row['track_root_kind'])
            : $this->access->itemAccessible($identity, (int) $row['media_item_id']);
        if (!$reachable) {
            $row['media_item_id'] = null;
            if (array_key_exists('track_title', $row)) {
                $row['track_title'] = null;
                $row['track_artist'] = null;
                $row['track_duration_ms'] = null;
            }
        }
        return $row;
    }

    /**
     * Store what this device is playing, and answer whether it was taken over.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,yielded_to:string|null}
     */
    public function savePlaybackQueue(Identity $identity, array $payload, string $sessionFingerprint = ''): array
    {
        $deviceId = self::deviceIdentifier($payload['device_id'] ?? null);
        if ($identity->isGuest) {
            // A guest is not an account anybody hands playback to.
            return ['success' => true, 'yielded_to' => null];
        }
        $itemId = $payload['media_item_id'] ?? null;
        $itemId = $itemId === null ? null : Input::positiveId($itemId);
        $source = self::queueSourcePayload($payload['source'] ?? null);
        $row = [
            'user_id' => $identity->userId,
            'device_id' => $deviceId,
            'device_label' => Input::clippedText($payload['device_label'] ?? null, 64),
            'source_json' => $source === null ? null : json_encode($source, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
            'queue_offset' => Input::boundedNumber($payload['offset'] ?? 0, 0, 100000000, true),
            'queue_total' => Input::boundedNumber($payload['total'] ?? 0, 0, 100000000, true),
            'media_item_id' => $itemId,
            'position_ms' => Input::boundedNumber($payload['position_ms'] ?? 0, 0, 31536000000, true),
            'is_playing' => ($payload['is_playing'] ?? false) === true ? 1 : 0,
            'repeat_mode' => Input::enumValue($payload['repeat'] ?? 'off', ['off', 'once', 'one', 'all']),
            'context' => Input::clippedText($payload['context'] ?? null, 191),
        ];
        // A track that has since been removed from the catalogue must not take the whole save down with a foreign key
        // error — and one from a library this account cannot reach is not stored at all: the device listing joins the
        // title back, so storing it would turn any number into a way of reading another library's titles.
        if ($itemId !== null && !$this->access->itemAccessible($identity, $itemId)) {
            $row['media_item_id'] = null;
        }
        $row['session_fingerprint'] = preg_match('/^[0-9a-f]{64}$/D', $sessionFingerprint) === 1
            ? $sessionFingerprint
            : null;
        $this->database->beginTransaction();
        try {
            $claim = $this->database->prepare(
                'SELECT IF(yielded_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 120 SECOND), yielded_to, NULL)
                   FROM playback_queues
                  WHERE user_id = :user_id AND device_id = :device_id FOR UPDATE'
            );
            $claim->execute(['user_id' => $identity->userId, 'device_id' => $deviceId]);
            $mark = $claim->fetchColumn();
            $yieldedTo = $row['is_playing'] === 1 && is_string($mark) ? $mark : null;
            $statement = $this->database->prepare(
                'INSERT INTO playback_queues
                    (user_id, device_id, device_label, session_hash, source_json,
                     queue_offset, queue_total, media_item_id, position_ms, is_playing, repeat_mode, context,
                     yielded_to)
                 VALUES
                    (:user_id, :device_id, :device_label, UNHEX(:session_fingerprint), :source_json,
                     :queue_offset, :queue_total, :media_item_id, :position_ms, :is_playing, :repeat_mode,
                     :context, NULL)
                 ON DUPLICATE KEY UPDATE
                    device_label = VALUES(device_label), session_hash = VALUES(session_hash),
                    source_json = VALUES(source_json),
                    queue_offset = VALUES(queue_offset), queue_total = VALUES(queue_total),
                    media_item_id = VALUES(media_item_id), position_ms = VALUES(position_ms),
                    is_playing = VALUES(is_playing), repeat_mode = VALUES(repeat_mode),
                    context = VALUES(context), yielded_to = IF(VALUES(is_playing) = 1, NULL, yielded_to)'
            );
            $statement->execute($row);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        // Rows nobody has touched for a month describe a browser that is not
        // coming back. Pruned the way audit_log is, without a scheduled job.
        if (random_int(1, 100) === 1) {
            $this->database->exec(
                'DELETE FROM playback_queues WHERE updated_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 30 DAY)'
            );
        }
        return ['success' => true, 'yielded_to' => $yieldedTo];
    }

    /**
     * Take another device's queue over.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function claimPlaybackQueue(Identity $identity, array $payload): array
    {
        $deviceId = self::deviceIdentifier($payload['device_id'] ?? null);
        $from = self::deviceIdentifier($payload['from_device_id'] ?? null);
        if ($identity->isGuest || $deviceId === $from) {
            throw new BridgeRequestException('Nie można przejąć własnej kolejki.');
        }
        $label = Input::clippedText($payload['device_label'] ?? null, 64);
        $this->database->beginTransaction();
        try {
            $statement = $this->database->prepare(
                'SELECT device_id, device_label, source_json, queue_offset, queue_total, media_item_id,
                        position_ms, is_playing, repeat_mode, context, updated_at
                   FROM playback_queues
                  WHERE user_id = :user_id AND device_id = :device_id FOR UPDATE'
            );
            $statement->execute(['user_id' => $identity->userId, 'device_id' => $from]);
            $row = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($row)) {
                throw new CatalogItemNotFoundException('To urządzenie nie ma już kolejki.');
            }
            // The assignments run left to right: is_playing is read before it is cleared.
            $mark = $this->database->prepare(
                'UPDATE playback_queues
                    SET yielded_to = IF(is_playing = 1 AND updated_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 120 SECOND), :label, NULL),
                        yielded_at = CURRENT_TIMESTAMP(6), is_playing = 0
                  WHERE user_id = :user_id AND device_id = :device_id'
            );
            $mark->execute([
                'label' => $label === '' ? 'inne urządzenie' : $label,
                'user_id' => $identity->userId,
                'device_id' => $from,
            ]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['queue' => self::publicPlaybackQueue($this->reachableQueueRow($identity, $row), $deviceId)];
    }

    /** A device names itself; the server only insists it is a short, plain token. */
    private static function deviceIdentifier(mixed $value): string
    {
        if (!is_string($value) || preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $value) !== 1) {
            throw new BridgeRequestException();
        }
        return $value;
    }

    /**
     * The client's description of its queue, filtered key by key.
     *
     * @return array<string, mixed>|null
     */
    private static function queueSourcePayload(mixed $value): ?array
    {
        if (!is_array($value)) {
            return null;
        }
        $kind = Input::enumValue($value['kind'] ?? '', ['directory', 'collection']);
        $source = [
            'kind' => $kind,
            'id' => Input::positiveId($value['id'] ?? null),
            'query' => Input::clippedText($value['query'] ?? null, 191),
            'shuffleMode' => Input::enumValue($value['shuffleMode'] ?? 'off', PlayQueue::SHUFFLE_MODES),
            'shuffleSeed' => Input::optionalText($value['shuffleSeed'] ?? null, 64) ?? '',
        ];
        // What the dock names as "playing from" on the device that takes the
        // queue over — display only, so it is clipped and never trusted.
        $label = Input::clippedText($value['label'] ?? null, 255);
        if ($label !== '') {
            $source['label'] = $label;
        }
        if ($kind === 'directory') {
            $source['sort'] = Input::enumValue($value['sort'] ?? 'path_asc', LibraryBrowser::SORTS);
            $filters = is_array($value['filters'] ?? null) ? array_intersect_key($value['filters'], array_flip(LibraryFilters::FILTERS)) : [];
            $filters = array_filter($filters, static fn (mixed $chosen): bool => is_string($chosen) && $chosen !== '' && mb_strlen($chosen) <= 64);
            if ($filters !== []) {
                $source['filters'] = $filters;
            }
        }
        if ($kind === 'collection' && is_bool($value['smart'] ?? null)) {
            $source['smart'] = $value['smart'];
        }
        if ($kind === 'collection') {
            $source['collectionSort'] = Input::enumValue(
                $value['collectionSort'] ?? 'position',
                Collections::COLLECTION_SORTS
            );
            $source['queueRating'] = CollectionRules::queueRatingMode($value['queueRating'] ?? null);
            $source['queueFavorite'] = CollectionRules::queueFavoriteMode($value['queueFavorite'] ?? null);
            $owner = Input::clippedText($value['ownerName'] ?? null, 191);
            if ($owner !== '') {
                $source['ownerName'] = $owner;
            }
        }
        return $source;
    }

    /**
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private static function publicPlaybackQueue(array $row, string $deviceId): array
    {
        $source = $row['source_json'] === null
            ? null
            : json_decode((string) $row['source_json'], true, 8, JSON_THROW_ON_ERROR);
        return [
            'device_id' => (string) $row['device_id'],
            'device_label' => (string) ($row['device_label'] ?? ''),
            'is_current' => (string) $row['device_id'] === $deviceId,
            'source' => is_array($source) ? $source : null,
            'offset' => (int) $row['queue_offset'],
            'total' => (int) $row['queue_total'],
            'media_item_id' => $row['media_item_id'] === null ? null : (int) $row['media_item_id'],
            'position_ms' => (int) $row['position_ms'],
            'is_playing' => (int) $row['is_playing'] === 1,
            'repeat' => (string) ($row['repeat_mode'] ?? 'off'),
            'context' => (string) ($row['context'] ?? ''),
            'updated_at' => (string) $row['updated_at'],
            // Signed in there right now (visibleQueueDevices); a claimed row
            // carries no session state and is the caller's to play anyway.
            'is_live' => (bool) ($row['is_live'] ?? true),
            'track' => array_key_exists('track_title', $row) && $row['track_title'] !== null
                ? [
                    'title' => (string) $row['track_title'],
                    'artist' => $row['track_artist'] === null ? null : (string) $row['track_artist'],
                    'duration_ms' => (int) ($row['track_duration_ms'] ?? 0),
                ]
                : null,
        ];
    }
}
