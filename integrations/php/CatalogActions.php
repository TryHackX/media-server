<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

require_once __DIR__ . '/PermissionGroups.php';
require_once __DIR__ . '/AccountGateway.php';
require_once __DIR__ . '/LibraryBrowser.php';

final class CatalogActions
{
    /**
     * Icon styles of Font Awesome Pro the panel may choose — four families in
     * four weights. Whether a build actually has the package is the client's
     * business (frontend/scripts/icon-packs.mjs); without it, "pro" quietly
     * draws Free. The frontend test icon-styles.test.ts compares this list with
     * its own.
     */
    private const ICON_PACKS = ['free', 'pro'];
    private const ICON_STYLES = ['classic-solid', 'classic-regular', 'classic-light', 'classic-thin', 'duotone-solid', 'duotone-regular', 'duotone-light', 'duotone-thin', 'sharp-solid', 'sharp-regular', 'sharp-light', 'sharp-thin', 'sharp-duotone-solid', 'sharp-duotone-regular', 'sharp-duotone-light', 'sharp-duotone-thin'];

    /**
     * Every visualiser the server knows, in running order.
     *
     * Must match defaultVisualizerOrder in
     * frontend/src/shared/visualizations/registry.ts. This list used to be
     * written out twice — once to validate a save and once to read settings back
     * — and the reader silently discarded any stored value containing an
     * identifier it did not recognise. A newly added plugin was therefore saved
     * correctly and then dropped on the way out, so it never reached the client.
     */
    private const VISUALIZER_IDS = [
        // Internal: the player's own visualizations as presets of one plugin.
        'internal',
        // "Ulubione": the account's favourite presets of every visualizer, played in turn.
        'favorites',
        // MilkDrop through butterchurn (WebGL 2 + WebAssembly); the second one
        // plays only the presets Ryan Geiss made. New to every install, so they
        // arrive enabled — see settingsSnapshot.
        'milkdrop', 'geiss',
        // Geiss (Winamp): Ryan Geiss's Geiss 4.30 plug-in ported from its BSD source, its 25 maps
        // as presets. The id is the one of "Geiss Classic", the look-alike it replaced.
        'geiss-classic',
        // Winamp AVS through vendored webvs; offered only by builds with presets.
        'avs',
        // VoltViz: voltviz's own visualizations (vendored, three.js / WebGPU) as
        // presets. New to every install, so it arrives enabled.
        'voltviz',
        // Formy dźwięku: the project's own 3D visualizations (plain WebGL 2) as presets.
        'soundforms',
        // Shadery: Monkey Hi Hat's and music_visualizer's shaders (WebGL 2) as presets;
        // offered only by builds with them in frontend/vendor. New to every install, so
        // it arrives enabled.
        'shaders',
        // Klasyka retro: the Atari Video Music (a simulation of its circuit), tracker screens
        // and, in builds with the port in frontend/vendor/cthugha, Cthugha-L — as presets.
        // New to every install, so it arrives enabled.
        'retro',
    ];

    /**
     * Visualizers tried and taken out again before they were ever committed (Party Mode,
     * Snow Globe). A browser still running a bundle that knew them may post them; they are
     * dropped instead of failing the whole save.
     */
    private const REMOVED_VISUALIZERS = ['party-mode', 'snowglobe'];

    /** How many presets one account may star in one visualizer. */
    private const VISUALIZER_FAVORITES_LIMIT = 500;

    /**
     * The player's own visualizations, each a plugin of its own until Internal took them over
     * (08.11.2026). A stored order or enabled list that names them means Internal, in the place
     * of the first of them, and enabled when any of them was.
     */
    private const FORMER_INTERNAL_VISUALIZERS = [
        'snow-spectrum', 'poweramp', 'solar-flare', 'flow-field', 'warp-tunnel', 'kaleidoscope',
        'ring-warp', 'orbit-analyzer', 'glitch-spectrum', 'prism-tunnel', 'chromatic-cathedral',
        'quantum-ribbon', 'milkdrop-pulse', 'neon-metropolis', 'particle-spectrum', 'vortex',
    ];

    /** Library listing orders accepted as defaults and by the browser (mirrors LibraryBrowser). */
    public const LIBRARY_SORTS = LibraryBrowser::SORTS;

    /** The accounts that asked to be left out of what others are shown about plays. */
    public const UNCOUNTED_LISTENERS_SQL = "SELECT id FROM users WHERE JSON_UNQUOTE(JSON_EXTRACT(preferences_json, '$.uncounted')) = 'true'";

    /**
     * Orders a playlist (collection) can be read in.
     *
     * These are item orders, not folder orders: a playlist has no folders, so the
     * library's 'random (folders)' and 'size' have no meaning here. 'position' is
     * the order the owner arranged manually; on a rule-based list, where there is
     * no manual order, it reads as title ascending. 'random' needs a seed, so the
     * order stays stable while paging.
     */
    public const COLLECTION_SORTS = [
        'position', 'title_asc', 'title_desc', 'own_rating_desc',
        'rating_desc', 'plays_desc', 'added_desc', 'random',
    ];

    /** How many tracks a playlist card may draw its fallback cover from. */
    private const PREVIEW_CANDIDATES = 16;

    /** How long the audit trail is kept; older entries are pruned as new ones arrive. */
    private const AUDIT_RETENTION_DAYS = 365;

    /**
     * Per-request effective permissions, by account. One request is one caller
     * almost everywhere — but not quite (a guest link acts as its author), and
     * a cache that remembered only "the" answer gave the first account's rights
     * to whoever was asked about next.
     *
     * @var array<int, array<string, bool|int|string>>
     */
    private array $effectivePermissions = [];

    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * Half a star to five, or null for "no opinion".
     *
     * The same scale everywhere a rating is given — a track, and now a playlist —
     * so the rule lives in one place instead of being restated per action.
     */
    private static function ratingValue(mixed $value): ?float
    {
        if ($value === null) {
            return null;
        }
        if (!is_int($value) && !is_float($value)) {
            throw new BridgeRequestException();
        }
        $rating = (float) $value;
        if ($rating < 0.5 || $rating > 5 || abs($rating * 2 - round($rating * 2)) > 0.0001) {
            throw new BridgeRequestException('Ocena musi mieścić się w zakresie 0.5–5 co pół gwiazdki.');
        }
        return $rating;
    }

    /** @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function rate(LegacyIdentity $identity, array $payload): array
    {
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        $hasRating = array_key_exists('rating', $payload);
        $hasFavorite = array_key_exists('favorite', $payload);
        if ($hasRating) {
            $this->assertPermission($identity, 'can_rate');
        }
        if ($hasFavorite) {
            $this->assertPermission($identity, 'can_favorite');
        }
        if (!$hasRating && !$hasFavorite) {
            throw new BridgeRequestException('Brak oceny lub ulubionego.');
        }
        $rating = $hasRating ? self::ratingValue($payload['rating']) : null;
        $favorite = $hasFavorite ? $payload['favorite'] : null;
        if ($hasFavorite && !is_bool($favorite)) {
            throw new BridgeRequestException();
        }
        $this->assertItem($identity, $itemId);

        $this->database->beginTransaction();
        try {
            // One statement, and no look at the row before it: of two requests that came together each waited for the
            // other's look at a row that was not there yet, and the database gave one of them up.
            // Only one that waited for the network gives way to a choice made since, on another device: of two made
            // together both are kept, whichever the database takes first.
            $newest = ($payload['age_ms'] ?? 0) === 0 ? 'TRUE' : 'updated_at <= VALUES(updated_at)';
            $this->database->prepare(
                'INSERT INTO user_ratings (user_id, media_item_id, rating, favorite, updated_at)
                 VALUES (:user_id, :item_id, :rating, :favorite, ' . self::happened($payload) . ')
                 ON DUPLICATE KEY UPDATE
                   rating = IF(:has_rating = 1 AND (rating IS NULL OR ' . $newest . '), VALUES(rating), rating),
                   favorite = IF(:has_favorite = 1 AND ' . $newest . ', VALUES(favorite), favorite),
                   updated_at = GREATEST(updated_at, VALUES(updated_at))'
            )->execute([
                'user_id' => $identity->userId,
                'item_id' => $itemId,
                'rating' => $rating,
                'favorite' => (int) $favorite,
                'has_rating' => (int) $hasRating,
                'has_favorite' => (int) $hasFavorite,
            ]);
            $statement = $this->database->prepare('SELECT rating, favorite FROM user_ratings WHERE user_id = :user_id AND media_item_id = :item_id');
            $statement->execute(['user_id' => $identity->userId, 'item_id' => $itemId]);
            $saved = $statement->fetch(PDO::FETCH_ASSOC);
            $this->audit($identity->userId, 'media.rating', 'media_item', (string) $itemId, [
                'rating' => $saved['rating'] === null ? null : (float) $saved['rating'],
                'favorite' => (int) $saved['favorite'] === 1,
            ]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return $this->ratingSummary($identity->userId, $itemId);
    }

    /** @param array<string, mixed> $payload */
    public function playback(LegacyIdentity $identity, array $payload): array
    {
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        $event = $payload['event'] ?? null;
        $position = $payload['position_ms'] ?? 0;
        if (!is_string($event) || !in_array($event, ['start', 'progress', 'complete'], true)) {
            throw new BridgeRequestException();
        }
        if (!is_int($position) || $position < 0 || $position > 31_536_000_000) {
            throw new BridgeRequestException();
        }
        $this->assertItem($identity, $itemId);
        if ($identity->isGuest) {
            return ['success' => true];
        }

        $increment = $event === 'start' ? 1 : 0;
        $storedPosition = $event === 'complete' ? 0 : $position;
        $this->database->beginTransaction();
        try {
            // A 'start' counts a play and leaves the place alone: a zero with a play counted
            // means "watched to the end" everywhere else. It also clears an earlier dismissal:
            // hiding a film from the shelf says "not now", and sitting down to watch it again
            // answers that. Progress alone must not, or an accidental click would undo the choice.
            // One that waited for the network counts as a play all the same, but a place saved since, on another
            // device, stays. The time comes last: what stands before it still compares with the old one.
            $statement = $this->database->prepare(
                'INSERT INTO playback_stats (user_id, media_item_id, play_count, last_position_ms, last_played_at)
                 VALUES (:user_id, :item_id, :increment, :position, ' . self::happened($payload) . ')
                 ON DUPLICATE KEY UPDATE
                   play_count = play_count + VALUES(play_count),
                   last_position_ms = IF(VALUES(play_count) > 0 OR VALUES(last_played_at) < last_played_at, last_position_ms, VALUES(last_position_ms)),
                   continue_hidden_at = IF(VALUES(play_count) > 0 AND VALUES(last_played_at) >= COALESCE(continue_hidden_at, VALUES(last_played_at)), NULL, continue_hidden_at),
                   last_played_at = GREATEST(COALESCE(last_played_at, VALUES(last_played_at)), VALUES(last_played_at))'
            );
            $statement->execute([
                'user_id' => $identity->userId,
                'item_id' => $itemId,
                'increment' => $increment,
                'position' => $storedPosition,
            ]);
            if ($increment === 1) {
                $statement = $this->database->prepare(
                    'INSERT INTO media_play_totals (media_item_id, play_count, last_played_at)
                     VALUES (:item_id, 1, CURRENT_TIMESTAMP(6))
                     ON DUPLICATE KEY UPDATE play_count = play_count + 1, last_played_at = CURRENT_TIMESTAMP(6)'
                );
                $statement->execute(['item_id' => $itemId]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true];
    }

    /**
     * @param array<string, mixed> $payload
     * @return array{success:true}
     */
    public function chooseTracks(LegacyIdentity $identity, array $payload): array
    {
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        $this->assertItem($identity, $itemId, 'video');
        (new TrackChoices($this->database))->save($identity, $itemId, $payload);
        return ['success' => true];
    }

    /**
     * Take one title off the "continue" shelf without touching its history.
     *
     * "I am done with this" and "I never played this" are different statements.
     * Deleting the playback row would erase the play count and the date as well,
     * so the row stays and only stops being offered; playing the file again
     * clears the flag (see playback()).
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,hidden:bool}
     */
    public function dismissContinue(LegacyIdentity $identity, array $payload): array
    {
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        $hidden = $payload['hidden'] ?? true;
        if (!is_bool($hidden)) {
            throw new BridgeRequestException();
        }
        $this->assertItem($identity, $itemId);
        if ($identity->isGuest) {
            // A guest keeps no history, so there is nothing to hide.
            return ['success' => true, 'hidden' => false];
        }
        $statement = $this->database->prepare(
            'UPDATE playback_stats
                SET continue_hidden_at = ' . ($hidden ? 'CURRENT_TIMESTAMP(6)' : 'NULL') . '
              WHERE user_id = :user_id AND media_item_id = :item_id'
        );
        $statement->execute(['user_id' => $identity->userId, 'item_id' => $itemId]);
        return ['success' => true, 'hidden' => $hidden];
    }

    /**
     * Every device of this account and what it was playing.
     *
     * The listing is what makes "hand playback over" possible at all: until the
     * queue was on the server, one browser could not know another existed. Rows
     * are returned newest first and the caller's own device is marked rather
     * than removed, so a client can tell "my queue" from "the other room"
     * without matching identifiers itself.
     *
     * Which devices are listed follows the sessions that saved them
     * (visibleQueueDevices): a device whose session is open is "live", one whose
     * session was closed is left out, and the rest stays for a week as "recent".
     * Open means what the session panel means by it — seen within the lifetime
     * PHP itself still accepts — so the two lists never disagree.
     *
     * @return array<int, array<string, mixed>>
     */
    public function playbackQueues(LegacyIdentity $identity, string $deviceId, int $lifetimeSeconds): array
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

    /** How long a device nobody is signed in on stays listed as "recent". */
    private const RECENT_DEVICE_DAYS = 7;

    /**
     * Which stored queues the device list shows, from newest to oldest rows.
     *
     * - the asking device's own row always (the client leaves it out itself);
     * - a device whose session is open: listed as live, to take over;
     * - a device whose session was closed — signed out, closed from the session
     *   panel, or by a new password: not listed; whoever ended it meant it;
     * - any other (its session expired, or the row predates sessions being
     *   stored): listed as recent, to resume here, for a week — unless a newer
     *   row already carries its name. A browser whose site data was cleared
     *   comes back as a new device under the same name ("Android · Chrome"
     *   twice); only the newest of a name is somebody's device today.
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
        // Another live device's name wins over every idle row of that name, even
        // a newer one (a paused player stops saving, its session does not):
        // that is most likely the same browser under a new id. Among idle rows
        // the newest of a name stays. The asking device's own name hides
        // nothing — an idle row of that name is a second computer of the same
        // make, or this browser's queue from before its data was cleared, and
        // either can still be resumed here. A row without a name is nobody
        // else's duplicate.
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
     * Only the account's own rows, and never the asking device's: a device that
     * is still in use saves again within seconds and would simply come back, so
     * the panel offers this for the recent ones only.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,forgotten:bool}
     */
    public function forgetPlaybackQueue(LegacyIdentity $identity, array $payload): array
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
     * A stored queue row with the track blanked out when the account can no
     * longer reach its library.
     *
     * The save refuses such a track, but a row written before a group lost a
     * library would otherwise keep naming it — and its title is exactly what
     * the library rule is there to keep to itself.
     *
     * @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private function reachableQueueRow(LegacyIdentity $identity, array $row): array
    {
        if ($row['media_item_id'] === null) {
            return $row;
        }
        // The listing joins the root in; the claim reads the bare row.
        $reachable = array_key_exists('track_root_kind', $row)
            ? is_string($row['track_root_kind']) && $this->rootAccessible($identity, $row['track_root_kind'])
            : $this->itemAccessible($identity, (int) $row['media_item_id']);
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
     * The answer is the whole handover mechanism: a playing device saves every
     * few seconds anyway, so it learns from its own next save that another
     * device claimed the queue, and pauses. Reading the mark clears it — one
     * handover, one pause. Only a save that says "playing" reads it: the tabs of
     * one browser share a device, and a silent one used to take the mark from
     * the one that played on. A mark older than two minutes is nobody's any more.
     *
     * The session saving the row is stored with it (`$sessionFingerprint`, the
     * hex SHA-256 user_sessions keys on), so the device list can tell a device
     * somebody is signed in on from one whose session has ended.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,yielded_to:string|null}
     */
    public function savePlaybackQueue(LegacyIdentity $identity, array $payload, string $sessionFingerprint = ''): array
    {
        $deviceId = self::deviceIdentifier($payload['device_id'] ?? null);
        if ($identity->isGuest) {
            // A guest is not an account anybody hands playback to.
            return ['success' => true, 'yielded_to' => null];
        }
        $itemId = $payload['media_item_id'] ?? null;
        $itemId = $itemId === null ? null : self::positiveId($itemId);
        $source = self::queueSourcePayload($payload['source'] ?? null);
        $row = [
            'user_id' => $identity->userId,
            'device_id' => $deviceId,
            'device_label' => self::clippedText($payload['device_label'] ?? null, 64),
            'source_json' => $source === null ? null : json_encode($source, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE),
            'queue_offset' => self::boundedNumber($payload['offset'] ?? 0, 0, 100000000, true),
            'queue_total' => self::boundedNumber($payload['total'] ?? 0, 0, 100000000, true),
            'media_item_id' => $itemId,
            'position_ms' => self::boundedNumber($payload['position_ms'] ?? 0, 0, 31536000000, true),
            'is_playing' => ($payload['is_playing'] ?? false) === true ? 1 : 0,
            'repeat_mode' => self::enumValue($payload['repeat'] ?? 'off', ['off', 'once', 'one', 'all']),
            'context' => self::clippedText($payload['context'] ?? null, 191),
        ];
        // A track that has since been removed from the catalogue must not take
        // the whole save down with a foreign key error — and one from a library
        // this account cannot reach is not stored at all: the device listing
        // joins the title back, so storing it would turn any number into a way
        // of reading another library's titles. Both are dropped the same quiet
        // way, because this save runs every few seconds in the background and
        // has nobody to show a refusal to.
        if ($itemId !== null && !$this->itemAccessible($identity, $itemId)) {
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
     * The state comes back from the same statement that marks the other device,
     * so what gets rebuilt here is what was stored at the moment of the claim —
     * not whatever the listing said a minute ago. Claiming a device's own queue
     * is refused: a device cannot hand anything to itself, and letting it would
     * stamp a pause on the only player that is running.
     *
     * Only a device that plays is marked. One that stood paused, or whose tab is
     * closed, has nothing to stop, and the mark would wait for its next press of
     * play and silence it — the next day if need be.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function claimPlaybackQueue(LegacyIdentity $identity, array $payload): array
    {
        $deviceId = self::deviceIdentifier($payload['device_id'] ?? null);
        $from = self::deviceIdentifier($payload['from_device_id'] ?? null);
        if ($identity->isGuest || $deviceId === $from) {
            throw new BridgeRequestException('Nie można przejąć własnej kolejki.');
        }
        $label = self::clippedText($payload['device_label'] ?? null, 64);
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

    /**
     * The account's favourite visualizer presets, by visualizer, in the order they were starred.
     *
     * `stored` is false for a guest: the panel then keeps the favourites in the browser.
     *
     * @return array{stored: bool, favorites: array<string, list<array{id: string, label: string}>>|object}
     */
    public function visualizerFavorites(LegacyIdentity $identity): array
    {
        if ($identity->isGuest) {
            return ['stored' => false, 'favorites' => (object) []];
        }
        return ['stored' => true, 'favorites' => $this->favoritePresetsOf($identity->userId, null) ?: (object) []];
    }

    /**
     * Star or unstar presets of one visualizer: `visualizer_id` and `presets`, a list of
     * `{id, label, favorite}` — one when the star is clicked, the browser's whole list the first
     * time the account sees it. The answer is that visualizer's list as it now stands.
     *
     * @param array<string, mixed> $payload
     * @return array{success: true, favorites: list<array{id: string, label: string}>}
     */
    public function saveVisualizerFavorites(LegacyIdentity $identity, array $payload): array
    {
        if ($identity->isGuest) {
            throw new BridgeAuthorizationException('Ulubione wizualizacji należą do konta.');
        }
        $visualizerId = $payload['visualizer_id'] ?? null;
        // "Ulubione" lists the favourites of the others; it has none of its own.
        if (!is_string($visualizerId) || !in_array($visualizerId, self::VISUALIZER_IDS, true) || $visualizerId === 'favorites') {
            throw new BridgeRequestException();
        }
        $presets = $payload['presets'] ?? null;
        if (!is_array($presets) || !array_is_list($presets) || $presets === []
            || count($presets) > self::VISUALIZER_FAVORITES_LIMIT) {
            throw new BridgeRequestException();
        }
        $changes = [];
        foreach ($presets as $preset) {
            if (!is_array($preset) || !is_bool($preset['favorite'] ?? null)) {
                throw new BridgeRequestException();
            }
            $changes[] = [
                'id' => self::presetText($preset['id'] ?? null, false),
                'label' => self::presetText($preset['label'] ?? '', true),
                'favorite' => $preset['favorite'],
            ];
        }
        $this->database->beginTransaction();
        try {
            // A label that comes empty (a browser that never knew it) leaves the stored one.
            $star = $this->database->prepare(
                "INSERT INTO visualizer_favorites (user_id, visualizer_id, preset_id, preset_label)
                 VALUES (:user_id, :visualizer_id, :preset_id, :preset_label)
                 ON DUPLICATE KEY UPDATE preset_label = IF(VALUES(preset_label) = '', preset_label, VALUES(preset_label))"
            );
            $unstar = $this->database->prepare(
                'DELETE FROM visualizer_favorites
                  WHERE user_id = :user_id AND visualizer_id = :visualizer_id AND preset_id = :preset_id'
            );
            foreach ($changes as $change) {
                $key = ['user_id' => $identity->userId, 'visualizer_id' => $visualizerId, 'preset_id' => $change['id']];
                if ($change['favorite']) {
                    $star->execute($key + ['preset_label' => $change['label']]);
                } else {
                    $unstar->execute($key);
                }
            }
            $count = $this->database->prepare(
                'SELECT COUNT(*) FROM visualizer_favorites WHERE user_id = :user_id AND visualizer_id = :visualizer_id'
            );
            $count->execute(['user_id' => $identity->userId, 'visualizer_id' => $visualizerId]);
            if ((int) $count->fetchColumn() > self::VISUALIZER_FAVORITES_LIMIT) {
                throw new BridgeRequestException(sprintf(
                    'W jednej wizualizacji może być najwyżej %d ulubionych.',
                    self::VISUALIZER_FAVORITES_LIMIT
                ));
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return [
            'success' => true,
            'favorites' => $this->favoritePresetsOf($identity->userId, $visualizerId)[$visualizerId] ?? [],
        ];
    }

    /**
     * One account's favourites, by visualizer, oldest first; of all visualizers or of one.
     *
     * @return array<string, list<array{id: string, label: string}>>
     */
    private function favoritePresetsOf(int $userId, ?string $visualizerId): array
    {
        $statement = $this->database->prepare(
            'SELECT visualizer_id, preset_id, preset_label FROM visualizer_favorites
              WHERE user_id = :user_id' . ($visualizerId === null ? '' : ' AND visualizer_id = :visualizer_id') . '
              ORDER BY created_at, preset_id'
        );
        $statement->execute(['user_id' => $userId] + ($visualizerId === null ? [] : ['visualizer_id' => $visualizerId]));
        $favorites = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $favorites[(string) $row['visualizer_id']][] = [
                'id' => (string) $row['preset_id'],
                'label' => (string) $row['preset_label'],
            ];
        }
        return $favorites;
    }

    /**
     * A preset's identifier or label: valid UTF-8 without control characters, at most 255
     * characters (the column), taken exactly as sent — an identifier is matched character for
     * character, so nothing is trimmed off it. An identifier may not be empty; a label may.
     */
    private static function presetText(mixed $value, bool $mayBeEmpty): string
    {
        if (!is_string($value) || ($value === '' && !$mayBeEmpty)
            || preg_match('//u', $value) !== 1 || preg_match('/[\x00-\x1F\x7F]/u', $value) === 1
            || mb_strlen($value, 'UTF-8') > 255) {
            throw new BridgeRequestException();
        }
        return $value;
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
     * Kept as one JSON column because the server never reasons about it — but
     * "never reasons about it" is not "accepts anything": every key is known
     * here, so what lands in the column is a shape this code chose.
     *
     * @return array<string, mixed>|null
     */
    private static function queueSourcePayload(mixed $value): ?array
    {
        if (!is_array($value)) {
            return null;
        }
        $kind = self::enumValue($value['kind'] ?? '', ['directory', 'collection']);
        $source = [
            'kind' => $kind,
            'id' => self::positiveId($value['id'] ?? null),
            'query' => self::clippedText($value['query'] ?? null, 191),
            'shuffleMode' => self::enumValue($value['shuffleMode'] ?? 'off', LibraryBrowser::SHUFFLE_MODES),
            'shuffleSeed' => self::optionalText($value['shuffleSeed'] ?? null, 64) ?? '',
        ];
        // What the dock names as "playing from" on the device that takes the
        // queue over — display only, so it is clipped and never trusted.
        $label = self::clippedText($value['label'] ?? null, 255);
        if ($label !== '') {
            $source['label'] = $label;
        }
        if ($kind === 'directory') {
            $source['sort'] = self::enumValue($value['sort'] ?? 'path_asc', self::LIBRARY_SORTS);
            $filters = is_array($value['filters'] ?? null) ? array_intersect_key($value['filters'], array_flip(LibraryBrowser::FILTERS)) : [];
            $filters = array_filter($filters, static fn (mixed $chosen): bool => is_string($chosen) && $chosen !== '' && mb_strlen($chosen) <= 64);
            if ($filters !== []) {
                $source['filters'] = $filters;
            }
        }
        if ($kind === 'collection' && is_bool($value['smart'] ?? null)) {
            $source['smart'] = $value['smart'];
        }
        if ($kind === 'collection') {
            $source['collectionSort'] = self::enumValue(
                $value['collectionSort'] ?? 'position',
                self::COLLECTION_SORTS
            );
            $source['queueRating'] = self::queueRatingMode($value['queueRating'] ?? null);
            $source['queueFavorite'] = self::queueFavoriteMode($value['queueFavorite'] ?? null);
            $owner = self::clippedText($value['ownerName'] ?? null, 191);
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

    /**
     * Sessions that are open right now.
     *
     * "Open" is what trackSession() would still let in: seen inside the time an
     * unused session is kept.
     *
     * An administrator sees every account's sessions, anybody else sees their
     * own — the same rule the activity log follows. The identifier the client
     * gets back is the session's fingerprint, never the session itself; it is
     * what "close this one" refers to.
     *
     * @return array<int, array<string, mixed>>
     */
    public function activeSessions(
        LegacyIdentity $identity,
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
     * Takes effect on the closed session's next request — the bridge checks the
     * row on every authenticated call. There is no way to reach into another
     * browser and end it sooner, and the alternative (keeping session
     * identifiers so they could be deleted directly) would be a far worse trade
     * than a few seconds' delay.
     *
     * An administrator may close anybody's session; anybody else may close their
     * own. Signing another account out is the kind of thing that should leave a
     * trace, so it is audited either way.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,closed:int}
     */
    public function revokeSessions(LegacyIdentity $identity, array $payload): array
    {
        $fingerprint = self::optionalText($payload['fingerprint'] ?? null, 64);
        $keep = self::optionalText($payload['keep_fingerprint'] ?? null, 64);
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
            // Whose session this is decides whether it may be closed, and is
            // what the audit entry names. (The entry used to name nobody, and a
            // plain administrator could close a superadministrator's session
            // by its fingerprint.)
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
                ? self::positiveId($payload['user_id'])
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
            $this->audit($identity->userId, 'session.revoke', 'user', (string) $subject, [
                'closed' => $closed,
                'scope' => $fingerprint !== null ? 'one' : 'others',
            ]);
        }
        return ['success' => true, 'closed' => $closed];
    }

    /** Another account's sessions: an administrator's business, and an administrator's own only a superadministrator's. */
    private function assertSessionsManageable(LegacyIdentity $identity, int $userId): void
    {
        self::assertAdmin($identity);
        $statement = $this->database->prepare('SELECT role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $role = $statement->fetchColumn();
        if (is_string($role) && in_array($role, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może zamykać sesje administratorów.');
        }
    }

    /**
     * Which libraries the caller's group may see, for callers that need both
     * answers at once rather than a refusal for one of them.
     *
     * @return array{music:bool,movies:bool}
     */
    public function accessibleLibraries(LegacyIdentity $identity): array
    {
        return $this->libraryAccess($identity);
    }

    /** @return array<string, mixed> */
    public function account(LegacyIdentity $identity, ?string $username = null): array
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
            $subjectId === $identity->userId => $this->collections($identity, enforcePermission: false, namesOnly: true),
            $identity->isOperator() || ($this->effectivePermissionsFor($identity)['can_browse_collections'] ?? false) === true => $this->collections($identity, null, 'all', 'public', false, ownerId: $subjectId),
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
        LegacyIdentity $identity,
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
            'unfinished' => LibraryBrowser::unfinishedSql(),
            'rated' => 'ur.rating IS NOT NULL',
            'unrated' => 'ur.rating IS NULL',
            'favorites' => 'ur.favorite = 1',
        ];
        if (!in_array($section, $sections, true) || !in_array($kind, $kinds, true) || !isset($filters[$filter]) || mb_strlen($query) > 191
            || !isset($sorts[$sort]) || $page < 1 || $page > 10000 || $limit < 1 || $limit > 100
            || ($sort === 'random' && preg_match('/^[A-Za-z0-9_-]{8,64}$/D', $randomSeed) !== 1)) {
            throw new BridgeRequestException();
        }
        $kind = $this->narrowLibraryKind($identity, $kind === 'all' ? null : $kind) ?? 'all';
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
        $where .= ' AND ' . ($kind === 'all' ? $this->accessibleRootSql($identity) : self::librarySql($kind)) . " AND {$filters[$filter]}";
        $words = [];
        if (trim($query) !== '') {
            [$matches, $words] = LibraryBrowser::searchRule(trim($query));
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
        self::bindParams($counted, $people + $words);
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
             LEFT JOIN (
               SELECT media_item_id, AVG(rating) AS avg_rating, COUNT(rating) AS rating_count
               FROM user_ratings GROUP BY media_item_id
             ) ra ON ra.media_item_id = mi.id
             {$where}
             ORDER BY {$sorts[$sort]}
             LIMIT :row_limit OFFSET :row_offset"
        );
        self::bindParams($statement, $people + $words + ($sort === 'random' ? ['random_seed' => $randomSeed] : [])
            + ['row_limit' => $limit, 'row_offset' => ($page - 1) * $limit]);
        $statement->execute();
        return ['items' => $statement->fetchAll(PDO::FETCH_ASSOC), 'total' => (int) $counted->fetchColumn()];
    }

    /** @return array<int, array{id:int,username:string,is_public:bool}> */
    public function profileSearch(LegacyIdentity $identity, string $query): array
    {
        $this->assertPermission($identity, 'can_browse_profiles');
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
    private function profileSubject(LegacyIdentity $identity, ?string $username): array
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
        $this->assertPermission($identity, 'can_browse_profiles');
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

    /**
     * Interface preferences that belong to the person, not the installation.
     *
     * Unknown keys are dropped and every value is clamped to the allowed set, so a
     * stored preference can never make the interface render something unexpected.
     *
     * @return array<string, mixed>
     */
    public static function normalizePreferences(mixed $raw): array
    {
        $stored = is_string($raw) ? json_decode($raw, true) : $raw;
        $queue = is_array($stored) && is_array($stored['queue'] ?? null) ? $stored['queue'] : [];
        $rating = $queue['rating'] ?? 'own';
        $language = is_array($stored) ? ($stored['language'] ?? null) : null;
        $theme = is_array($stored) ? ($stored['theme'] ?? null) : null;
        $tracks = is_array($stored) && is_array($stored['tracks'] ?? null) ? $stored['tracks'] : [];
        // ISO 639-2, as the files name their tracks; empty is the file's own first track, or no subtitles.
        $spoken = static fn (mixed $code): string => is_string($code) && preg_match('/^[a-z]{3}$/D', $code) === 1 ? $code : '';
        return [
            // Polish stays the default for accounts that never chose: reading the
            // browser's language instead would quietly switch the interface for
            // everyone who has been using it in Polish all along.
            'language' => in_array($language, ['pl', 'en'], true) ? $language : 'pl',
            // The interface's colours: 'emerald' (the original) or 'blue'
            // („Estoril Blue”). Kept with the account, so the choice follows the
            // person from one device to the next; an account that never chose,
            // and anything that is not one of the two names, is the original.
            'theme' => in_array($theme, ['emerald', 'blue'], true) ? $theme : 'emerald',
            'queue' => [
                'index' => ($queue['index'] ?? true) === true,
                'favorite' => ($queue['favorite'] ?? true) === true,
                'rating' => in_array($rating, ['own', 'average', 'none'], true) ? $rating : 'own',
            ],
            'uncounted' => is_array($stored) && ($stored['uncounted'] ?? false) === true,
            'hide_rude_presets' => is_array($stored) && ($stored['hide_rude_presets'] ?? false) === true,
            'level_loudness' => !is_array($stored) || ($stored['level_loudness'] ?? true) === true,
            'still_watching' => !is_array($stored) || ($stored['still_watching'] ?? true) === true,
            'tracks' => ['audio' => $spoken($tracks['audio'] ?? null), 'subtitles' => $spoken($tracks['subtitles'] ?? null)],
        ];
    }

    /** @return array<string, mixed> */
    public function preferences(LegacyIdentity $identity): array
    {
        $statement = $this->database->prepare('SELECT preferences_json FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $identity->userId]);
        return self::normalizePreferences($statement->fetchColumn());
    }

    /**
     * Only what the request names is changed. A page open since last week knows
     * the other settings as they were last week, and somebody may have changed
     * them on another device since.
     *
     * @param array<string, mixed> $payload
     */
    public function savePreferences(LegacyIdentity $identity, array $payload): array
    {
        $changed = is_array($payload['preferences'] ?? null) ? $payload['preferences'] : [];
        $queue = is_array($changed['queue'] ?? null) ? $changed['queue'] : [];
        $over = static fn (array $stored): array => self::normalizePreferences(['queue' => $queue + $stored['queue']] + $changed + $stored);
        if ($identity->isGuest) {
            return ['success' => true, 'preferences' => $over($this->preferences($identity))];
        }
        $this->database->beginTransaction();
        try {
            $statement = $this->database->prepare('SELECT preferences_json FROM users WHERE id = :user_id AND is_active = 1 FOR UPDATE');
            $statement->execute(['user_id' => $identity->userId]);
            $preferences = $over(self::normalizePreferences($statement->fetchColumn()));
            $this->database->prepare('UPDATE users SET preferences_json = :preferences WHERE id = :user_id AND is_active = 1')->execute([
                'preferences' => json_encode($preferences, JSON_THROW_ON_ERROR),
                'user_id' => $identity->userId,
            ]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'preferences' => $preferences];
    }

    public function setProfileVisibility(LegacyIdentity $identity, array $payload): array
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
            $this->audit($identity->userId, 'profile.visibility', 'user', (string) $identity->userId, [
                'public' => $isPublic,
            ]);
        }
        return ['success' => true, 'is_public' => $isPublic];
    }

    /** @return array<int, array<string, mixed>> */
    public function collections(
        LegacyIdentity $identity,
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
        $kind = $this->narrowLibraryKind($identity, $kind);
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
            $this->assertPermission($identity, 'can_browse_collections');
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
        // Manual lists share one shape, so their statistics and cover candidates
        // come from a single grouped query instead of one query per list.
        // Rule-based (smart) lists each carry their own filter and still need an
        // individual pass.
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
                // "Best rated" means the list people rated best, not the list
                // whose songs happen to be well rated — that is what the stars
                // on its card say, and a sort must agree with what it sorts.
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
    public function createCollection(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $name = self::optionalText($payload['name'] ?? null, 191);
        if ($name === null || mb_strlen($name) < 2) {
            throw new BridgeRequestException('Nazwa kolekcji musi mieć co najmniej 2 znaki.');
        }
        $kind = $payload['media_kind'] ?? null;
        if (!is_string($kind) || !in_array($kind, ['music', 'movies'], true)) {
            throw new BridgeRequestException();
        }
        $this->assertLibraryAccess($identity, $kind);
        $rules = self::collectionRules($payload['rules'] ?? null);
        $description = self::optionalText($payload['description'] ?? null, 500) ?? '';
        $queueRating = self::queueRatingMode($payload['queue_rating'] ?? null);
        $queueFavorite = self::queueFavoriteMode($payload['queue_favorite'] ?? null);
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
        $this->audit($identity->userId, 'collection.create', 'collection', (string) $id, [
            'name' => $name, 'media_kind' => $kind, 'smart' => $rules !== null,
        ]);
        return ['success' => true, 'id' => $id];
    }

    /**
     * How many items rules find for their author, before a list is saved with them.
     *
     * @param array<string, mixed> $payload
     * @return array{count:int}
     */
    public function countByRules(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $kind = $payload['media_kind'] ?? null;
        $rules = self::collectionRules($payload['rules'] ?? null);
        if (!in_array($kind, ['music', 'movies'], true) || $rules === null) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        $this->assertLibraryAccess($identity, $kind);
        [$join, $filter, $params] = self::collectionScopeSql(['media_kind' => $kind, 'owner_id' => $identity->userId], $rules);
        $statement = $this->database->prepare('SELECT COUNT(*)' . self::collectionItemFrom($join, false, $filter) . $filter);
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
        $statement->execute();
        return ['count' => (int) $statement->fetchColumn()];
    }

    /**
     * Change an owned collection: its name, description, rules, and how its queue is drawn.
     *
     * @param array<string, mixed> $payload
     */
    public function updateCollection(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $id = self::positiveId($payload['collection_id'] ?? null);
        $owned = $this->ownedCollection($identity, $id);
        $assignments = [];
        $params = ['id' => $id, 'user_id' => $identity->userId];
        $changes = [];
        if (array_key_exists('name', $payload)) {
            $name = self::optionalText($payload['name'], 191);
            if ($name === null || mb_strlen($name) < 2) {
                throw new BridgeRequestException('Nazwa kolekcji musi mieć co najmniej 2 znaki.');
            }
            $this->assertCollectionNameFree($identity->userId, (string) $owned['media_kind'], $name, $id);
            $assignments[] = 'name = :name';
            $params['name'] = $name;
            $changes['name'] = $name;
        }
        if (array_key_exists('description', $payload)) {
            $description = self::optionalText($payload['description'], 500) ?? '';
            $assignments[] = 'description = :description';
            $params['description'] = $description;
            $changes['description'] = $description;
        }
        // Display settings for the queue this list builds. Recorded in the audit
        // trail like everything else here, because switching to 'owner' makes the
        // author's ratings and favourites visible to everyone who plays the list.
        if (array_key_exists('queue_rating', $payload)) {
            $queueRating = self::queueRatingMode($payload['queue_rating']);
            $assignments[] = 'queue_rating = :queue_rating';
            $params['queue_rating'] = $queueRating;
            $changes['queue_rating'] = $queueRating;
        }
        if (array_key_exists('queue_favorite', $payload)) {
            $queueFavorite = self::queueFavoriteMode($payload['queue_favorite']);
            $assignments[] = 'queue_favorite = :queue_favorite';
            $params['queue_favorite'] = $queueFavorite;
            $changes['queue_favorite'] = $queueFavorite;
        }
        // A list keeps its kind: rules would hide what was put on it by hand.
        if (array_key_exists('rules', $payload)) {
            $rules = self::collectionRules($payload['rules']);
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
        $this->audit($identity->userId, 'collection.update', 'collection', (string) $id, $changes);
        return ['success' => true];
    }

    /**
     * One name per account and library (uq_user_collections_name).
     *
     * The key used to be the only thing saying so: a second "Wieczór" came back
     * as a database error, the bridge answered 500, and the page — having
     * nothing to show — blamed a migration. Asked first, in the column's own
     * collation, so "WIECZÓR" is the same name here as it is to the key.
     */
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

    private const COLLECTION_NAME_TAKEN = 'Masz już playlistę o tej nazwie. Wybierz inną nazwę.';

    /** Two requests at once can both pass the question above; the key then answers, and says the same. */
    private static function collectionNameTaken(\PDOException $error): \Throwable
    {
        return (int) ($error->errorInfo[1] ?? 0) === 1062
            ? new BridgeRequestException(self::COLLECTION_NAME_TAKEN)
            : $error;
    }

    /**
     * Rewrite the manual order of an owned collection.
     *
     * The client sends the complete new order; items it omits keep their spot
     * relative to each other after the reordered block.
     *
     * @param array<string, mixed> $payload
     */
    public function reorderCollection(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $id = self::positiveId($payload['collection_id'] ?? null);
        $collection = $this->ownedCollection($identity, $id);
        if ($collection['rules_json'] !== null) {
            throw new BridgeRequestException('Inteligentna kolekcja jest wyliczana z reguł.');
        }
        $order = $payload['media_item_ids'] ?? null;
        if (!is_array($order) || !array_is_list($order) || $order === [] || count($order) > 1000) {
            throw new BridgeRequestException();
        }
        $ids = [];
        foreach ($order as $value) {
            if (!is_int($value) || $value < 1 || isset($ids[$value])) {
                throw new BridgeRequestException();
            }
            $ids[$value] = $value;
        }
        $this->database->beginTransaction();
        try {
            $statement = $this->database->prepare(
                'UPDATE user_collection_items SET position = :position
                 WHERE collection_id = :collection_id AND media_item_id = :item_id'
            );
            $position = 0;
            foreach ($ids as $itemId) {
                $position += 1;
                $statement->execute(['position' => $position, 'collection_id' => $id, 'item_id' => $itemId]);
            }
            // Anything the client did not mention keeps its relative order,
            // shifted after the reordered block.
            $rest = $this->database->prepare(
                'SELECT media_item_id FROM user_collection_items
                 WHERE collection_id = :collection_id ORDER BY position, media_item_id'
            );
            $rest->execute(['collection_id' => $id]);
            foreach ($rest->fetchAll(PDO::FETCH_COLUMN) as $existingId) {
                $existingId = (int) $existingId;
                if (!isset($ids[$existingId])) {
                    $position += 1;
                    $statement->execute(['position' => $position, 'collection_id' => $id, 'item_id' => $existingId]);
                }
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        $this->audit($identity->userId, 'collection.reorder', 'collection', (string) $id, ['items' => count($ids)]);
        return ['success' => true];
    }

    /**
     * Swap one item with its position-neighbour in an owned manual collection.
     *
     * This is O(1) regardless of collection size — no full-order rewrite and no
     * client-side prefetch of the whole list — so reordering scales past the
     * 1000-item cap of reorderCollection.
     *
     * @param array<string, mixed> $payload
     */
    public function moveCollectionItem(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $id = self::positiveId($payload['collection_id'] ?? null);
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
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
                    AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND " . self::librarySql($library) . "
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
     * One of the caller's own hand-made lists, held until the transaction ends: two changes that come together stand
     * in line for it, instead of each waiting for what the other has taken.
     *
     * @return string the library it belongs to
     */
    private function lockedManualCollection(LegacyIdentity $identity, int $id): string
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
    public function deleteCollection(LegacyIdentity $identity, array $payload): array
    {
        // One's own list may always be thrown away, and hidden again: a group that lost the right to make or
        // share them would otherwise leave its members' lists in public for good.
        $id = self::positiveId($payload['collection_id'] ?? null);
        $statement = $this->database->prepare(
            'DELETE FROM user_collections WHERE id = :id AND user_id = :user_id'
        );
        $statement->execute(['id' => $id, 'user_id' => $identity->userId]);
        if ($statement->rowCount() !== 1) {
            throw new CatalogItemNotFoundException('Kolekcja nie istnieje.');
        }
        $this->audit($identity->userId, 'collection.delete', 'collection', (string) $id, null);
        return ['success' => true];
    }

    /** @param array<string, mixed> $payload */
    public function setCollectionShared(LegacyIdentity $identity, array $payload): array
    {
        $id = self::positiveId($payload['collection_id'] ?? null);
        $shared = $payload['shared'] ?? null;
        if (!is_bool($shared)) {
            throw new BridgeRequestException();
        }
        if ($shared) {
            $this->assertPermission($identity, 'can_share');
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
        $this->audit($identity->userId, 'collection.share', 'collection', (string) $id, ['shared' => $shared]);
        return ['success' => true, 'shared' => $shared];
    }

    /**
     * A vote on the playlist itself.
     *
     * Rating a list is not rating its music. The tracks already carry their own
     * stars, and averaging them says how good the songs are — a question their
     * own ratings answered. What a playlist adds is the choosing: an order, a
     * mood, twelve tracks out of twelve thousand. That is what this rates.
     *
     * Anyone who can open the list can rate it, its author included: on a home
     * server the author is usually the only listener, and a feature that shut
     * them out would rate nothing at all. Passing null clears the vote, exactly
     * as clicking the same star twice does for a track.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function rateCollection(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_rate');
        $collectionId = self::positiveId($payload['collection_id'] ?? null);
        if (!array_key_exists('rating', $payload)) {
            throw new BridgeRequestException();
        }
        $rating = self::ratingValue($payload['rating']);
        // Reading the row is the access check: an own list, or one shared with us.
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->assertLibraryAccess($identity, (string) $collection['media_kind']);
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
        $this->audit($identity->userId, 'collection.rating', 'collection', (string) $collectionId, [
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
    public function setCollectionItems(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $collectionId = self::positiveId($payload['collection_id'] ?? null);
        $included = $payload['included'] ?? true;
        if (!is_bool($included)) {
            throw new BridgeRequestException();
        }
        $ids = self::itemIds($payload);
        $this->database->beginTransaction();
        try {
            $library = $this->lockedManualCollection($identity, $collectionId);
            // Adding is checked against the library and the caller's rights; taking
            // an item off one's own list is not, so a track that has since become
            // unreachable can still be removed rather than stick there for good.
            if ($included) {
                $ids = $this->reachableItems($identity, $ids, $library === 'music' ? 'audio' : 'video', $library);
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
                $this->audit($identity->userId, 'collection.item', 'collection', (string) $collectionId,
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
     * Give many files a heart at once, or take it away.
     *
     * @param array<string, mixed> $payload
     * @return array{changed:list<int>}
     */
    public function setFavorites(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_favorite');
        $favorite = $payload['favorite'] ?? null;
        if (!is_bool($favorite)) {
            throw new BridgeRequestException();
        }
        $ids = $this->reachableItems($identity, self::itemIds($payload), ['audio', 'video']);
        $holders = implode(', ', array_fill(0, count($ids), '?'));
        $this->database->beginTransaction();
        try {
            $statement = $this->database->prepare("SELECT media_item_id FROM user_ratings WHERE user_id = ? AND favorite = 1 AND media_item_id IN ({$holders})");
            $statement->execute([$identity->userId, ...$ids]);
            $loved = array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
            $changed = array_values($favorite ? array_diff($ids, $loved) : array_intersect($ids, $loved));
            if ($changed !== []) {
                $rows = [];
                foreach ($changed as $itemId) {
                    array_push($rows, $identity->userId, $itemId, (int) $favorite);
                }
                $this->database->prepare('INSERT INTO user_ratings (user_id, media_item_id, favorite, updated_at) VALUES '
                    . implode(', ', array_fill(0, count($changed), '(?, ?, ?, CURRENT_TIMESTAMP(6))'))
                    . ' ON DUPLICATE KEY UPDATE favorite = VALUES(favorite), updated_at = VALUES(updated_at)')->execute($rows);
                $this->audit($identity->userId, 'media.favorites', 'media_item', null, ['items' => count($changed), 'favorite' => $favorite]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['changed' => $changed];
    }

    /**
     * Give many files one genre; the other corrections of their descriptions stay.
     *
     * @param array<string, mixed> $payload `changes`: genres (null for the file's own) and the files that get each
     * @return array{before:list<array{genre:string|null,media_item_ids:list<int>}>} the same the other way round, for taking it back
     */
    public function setGenres(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_edit_metadata');
        $changes = $payload['changes'] ?? null;
        if (!is_array($changes) || !array_is_list($changes) || $changes === [] || count($changes) > self::MOST_AT_ONCE) {
            throw new BridgeRequestException();
        }
        $wanted = [];
        foreach ($changes as $change) {
            $genre = self::optionalText(is_array($change) ? $change['genre'] ?? null : null, 191);
            foreach ($this->reachableItems($identity, self::itemIds((array) $change), ['audio', 'video']) as $itemId) {
                $wanted[$itemId] = $genre;
            }
        }
        $ids = array_keys($wanted);
        $holders = implode(', ', array_fill(0, count($ids), '?'));
        $this->database->beginTransaction();
        try {
            $statement = $this->database->prepare("SELECT media_item_id, genre FROM media_metadata_overrides WHERE media_item_id IN ({$holders})");
            $statement->execute($ids);
            $before = $statement->fetchAll(PDO::FETCH_KEY_PAIR);
            $rows = [];
            foreach ($wanted as $itemId => $genre) {
                array_push($rows, $itemId, $genre, $identity->userId);
            }
            $this->database->prepare('INSERT INTO media_metadata_overrides (media_item_id, genre, updated_by) VALUES '
                . implode(', ', array_fill(0, count($wanted), '(?, ?, ?)'))
                . ' ON DUPLICATE KEY UPDATE genre = VALUES(genre), updated_by = VALUES(updated_by)')->execute($rows);
            $this->audit($identity->userId, 'media.genre', 'media_item', null, ['items' => count($wanted), 'genre' => implode(', ', array_unique(array_map(strval(...), $wanted)))]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        $groups = [];
        foreach ($ids as $itemId) {
            $genre = $before[$itemId] ?? null;
            $groups[(string) $genre] ??= ['genre' => $genre, 'media_item_ids' => []];
            $groups[(string) $genre]['media_item_ids'][] = $itemId;
        }
        return ['before' => array_values($groups)];
    }

    /**
     * One page of a playlist, in the order the caller asked for.
     *
     * Paging has two callers with different needs: the grid pages by `page`,
     * while the player walks a shuffled queue by absolute `offset`. A non-zero
     * offset therefore wins over the page number. `total` is the size of the
     * whole playlist, not of the window that was returned, so the interface can
     * name it before everything is loaded.
     *
     * @return array<string, mixed>
     */
    public function collectionPage(
        LegacyIdentity $identity,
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
        $this->assertLibraryAccess($identity, (string) $collection['media_kind']);
        $rules = self::storedRules($collection);
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = self::collectionOrderSql($sort, is_array($rules));
        $offset = $shuffleOffset > 0 ? $shuffleOffset : ($page - 1) * $limit;
        $queueRating = (string) ($collection['queue_rating'] ?? 'inherit');
        $queueFavorite = (string) ($collection['queue_favorite'] ?? 'inherit');
        // The author's stars are a second set of columns, not a replacement for
        // the reader's: a list can show "the owner's rating" while the reader
        // still rates from the same rows, and both are wanted at once. Joined
        // only when this list actually asks for them.
        $ownerId = (int) $collection['user_id'];
        $withOwner = $queueRating === 'owner' || $queueFavorite === 'owner';
        $total = $this->collectionEntryCount($identity, $collection, $rules);
        if ($aroundItemId !== null) {
            $ranked = $this->database->prepare(
                "SELECT ranked.place FROM (SELECT mi.id, ROW_NUMBER() OVER (ORDER BY {$order}) AS place"
                . self::collectionItemFrom($join, false, $filter . $order) . $filter . ') ranked WHERE ranked.id = :around_id'
            );
            self::bindIdentity($ranked, $identity);
            self::bindParams($ranked, $params);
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
        self::bindIdentity($statement, $identity);
        if ($withOwner) {
            $statement->bindValue(':owner_rating_user_id', $ownerId, PDO::PARAM_INT);
        }
        self::bindParams($statement, $params);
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
            'items' => LibraryBrowser::withSavedPositions($this->database, $identity, array_map([self::class, 'publicCollectionItem'], $rows)),
            'page' => $page,
            'has_more' => $hasMore,
            'offset' => $offset,
            'total' => $total,
            'sort' => $sort,
        ];
    }

    /**
     * ORDER BY for one playlist order.
     *
     * A rule-based list has no manual order, so 'position' falls back to the
     * title; 'added_desc' means "when it was put on the list" for a manual list
     * and "when it entered the catalogue" for a rule-based one.
     */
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
     * Same idea as LibraryBrowser::withDirectoryPreviews for folders: without an
     * own cover the card cycles through the artwork of what is on the list.
     *
     * @param array<string, mixed> $collection
     * @param array<string, mixed>|null $rules
     * @return array<int, array{id:int,kind:string}>
     */
    private function collectionPreviewCandidates(LegacyIdentity $identity, array $collection, ?array $rules): array
    {
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = is_array($rules) ? 'mi.id' : 'uci.position, mi.id';
        $statement = $this->database->prepare(
            'SELECT mi.id, mi.media_kind' . self::collectionItemFrom($join, false, $filter) . $filter .
            " ORDER BY {$order}
              LIMIT " . self::PREVIEW_CANDIDATES
        );
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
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
    public function archiveCollectionItemIds(LegacyIdentity $identity, int $collectionId, int $maximum = 1000): array
    {
        if ($maximum < 1 || $maximum > 1000) {
            throw new BridgeRequestException();
        }
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->assertLibraryAccess($identity, (string) $collection['media_kind']);
        $rules = self::storedRules($collection);
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $order = is_array($rules) ? 'mi.id' : 'uci.position, mi.id';
        $statement = $this->database->prepare(
            'SELECT mi.id' . self::collectionItemFrom($join, false, $filter) . $filter .
            " ORDER BY {$order}
              LIMIT :row_limit"
        );
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
        $statement->bindValue(':row_limit', $maximum + 1, PDO::PARAM_INT);
        $statement->execute();
        return LibraryBrowser::archived($statement->fetchAll(PDO::FETCH_COLUMN), $maximum);
    }

    /**
     * Every entry of a playlist as a light row, in the list's own order.
     *
     * Only what a file listing needs — id, title, artist, length and the
     * content fingerprint — so a whole list can be read in one statement
     * without the JSON columns the interface's cards carry. `$onlyItem` asks
     * whether one item is on the list, through exactly the same rules.
     *
     * @param array<string, mixed> $collection
     * @return list<array{id:int,title:string,artist:?string,media_kind:string,duration_ms:?int,fingerprint:?string}>
     */
    private function collectionEntries(
        LegacyIdentity $identity,
        array $collection,
        int $limit,
        ?int $onlyItem = null
    ): array {
        $rules = self::storedRules($collection);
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
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
        $statement->bindValue(':row_limit', max(1, $limit), PDO::PARAM_INT);
        $statement->execute();
        return array_map(static function (array $row): array {
            $path = is_string($row['relative_path'] ?? null) ? $row['relative_path'] : '';
            $title = is_string($row['title'] ?? null) ? trim($row['title']) : '';
            return [
                'id' => (int) $row['id'],
                'title' => $title !== '' ? $title : substr((string) strrchr('/' . $path, '/'), 1),
                'artist' => self::optionalString($row['artist'] ?? null),
                'media_kind' => (string) $row['media_kind'],
                'duration_ms' => $row['duration_ms'] === null ? null : (int) $row['duration_ms'],
                'fingerprint' => $row['content_fingerprint'] === null ? null : (string) $row['content_fingerprint'],
            ];
        }, $statement->fetchAll(PDO::FETCH_ASSOC));
    }

    /**
     * How many entries a playlist has, counted over the bare joins.
     *
     * The total needs no projection at all; counting over the full item select
     * read every JSON column of every track only to throw it away.
     *
     * @param array<string, mixed> $collection
     * @param array<string, mixed>|null $rules
     */
    private function collectionEntryCount(LegacyIdentity $identity, array $collection, ?array $rules): int
    {
        [$join, $filter, $params] = self::collectionScopeSql($collection, $rules);
        $statement = $this->database->prepare(
            'SELECT COUNT(*)' . self::collectionItemFrom($join, false, $filter) . $filter
        );
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /**
     * A playlist as a guest link to it may show it right now, read as the
     * account that made the link.
     *
     * Every check a reader of the list passes is passed again, on every visit:
     * the list must still be the author's or still shared, the author must
     * still have its library and — for somebody else's list — the right to
     * browse other people's lists. Checking only when the link was made left a
     * list its owner had since withdrawn readable by everybody holding a link
     * to it. A refusal surfaces as the exception the check raised; the caller
     * decides what a guest is told.
     *
     * With `$onlyItem` it answers whether that one item is on the list (an
     * empty `items` otherwise), without reading the rest.
     *
     * @return array{items: list<array<string, mixed>>, total: int}
     */
    public function guestCollection(LegacyIdentity $author, int $collectionId, int $limit, ?int $onlyItem = null): array
    {
        $collection = $this->accessibleCollection($author, $collectionId);
        $this->assertLibraryAccess($author, (string) $collection['media_kind']);
        $items = $this->collectionEntries($author, $collection, $limit, $onlyItem);
        return [
            'items' => $items,
            'total' => $onlyItem !== null
                ? count($items)
                : $this->collectionEntryCount($author, $collection, self::storedRules($collection)),
        ];
    }

    /** @return array{mime_type:string,image_data:string}|null */
    public function collectionArtwork(LegacyIdentity $identity, int $collectionId): ?array
    {
        $collection = $this->accessibleCollection($identity, $collectionId);
        // The cover belongs to the list, and the list to one library: the same
        // rule as reading the list itself.
        $this->assertLibraryAccess($identity, (string) $collection['media_kind']);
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
     * Set or clear the own cover of a playlist. Only its owner may do so.
     *
     * @param array<string, mixed> $payload
     */
    public function saveCollectionArtwork(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_create_collections');
        $collectionId = self::positiveId($payload['collection_id'] ?? null);
        $this->ownedCollection($identity, $collectionId);
        $dataUrl = $payload['data_url'] ?? null;
        if ($dataUrl === null) {
            $this->database->prepare(
                'DELETE FROM user_collection_artwork WHERE collection_id = :id'
            )->execute(['id' => $collectionId]);
            $this->touchCollection($collectionId);
            $this->audit($identity->userId, 'collection.artwork_remove', 'collection', (string) $collectionId, null);
            return ['success' => true, 'removed' => true];
        }
        [$mimeType, $image] = self::decodeArtwork($dataUrl);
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
        $this->audit($identity->userId, 'collection.artwork', 'collection', (string) $collectionId, [
            'mime_type' => $mimeType, 'bytes' => strlen($image),
        ]);
        return ['success' => true, 'removed' => false];
    }

    /**
     * Which of the given playlists have an own cover, and at what revision.
     *
     * The revision follows the stored image, so a replaced cover reaches the
     * browser instead of the hour-long cached copy of the previous one.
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

    /**
     * The cover somebody uploaded for a track, if any.
     *
     * Asked for by identity, because an uploaded cover is as much a part of the
     * item as its title: without the library check the preview route handed the
     * picture of any item to anybody who could count.
     *
     * @return array{mime_type:string,image_data:string}|null
     */
    public function artwork(LegacyIdentity $identity, int $itemId): ?array
    {
        $this->assertItem($identity, $itemId);
        $statement = $this->database->prepare(
            'SELECT mime_type, image_data FROM media_artwork_overrides WHERE media_item_id = :item_id LIMIT 1'
        );
        $statement->execute(['item_id' => $itemId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row) || !is_string($row['image_data'] ?? null)) {
            return null;
        }
        return ['mime_type' => (string) $row['mime_type'], 'image_data' => $row['image_data']];
    }

    /** @param array<string, mixed> $payload */
    public function saveArtwork(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_edit_metadata');
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        $this->assertItem($identity, $itemId, 'audio');
        $dataUrl = $payload['data_url'] ?? null;
        if ($dataUrl === null) {
            $this->database->prepare(
                'DELETE FROM media_artwork_overrides WHERE media_item_id = :item_id'
            )->execute(['item_id' => $itemId]);
            $this->audit($identity->userId, 'media.artwork_remove', 'media_item', (string) $itemId, null);
            return ['success' => true, 'removed' => true];
        }
        [$mimeType, $image] = self::decodeArtwork($dataUrl);
        $statement = $this->database->prepare(
            'INSERT INTO media_artwork_overrides (media_item_id, mime_type, image_data, content_hash, updated_by)
             VALUES (:item_id, :mime_type, :image_data, :content_hash, :updated_by)
             ON DUPLICATE KEY UPDATE mime_type = VALUES(mime_type), image_data = VALUES(image_data),
               content_hash = VALUES(content_hash), updated_by = VALUES(updated_by)'
        );
        $statement->bindValue(':item_id', $itemId, PDO::PARAM_INT);
        $statement->bindValue(':mime_type', $mimeType, PDO::PARAM_STR);
        $statement->bindValue(':image_data', $image, PDO::PARAM_LOB);
        $statement->bindValue(':content_hash', hash('sha256', $image, true), PDO::PARAM_LOB);
        $statement->bindValue(':updated_by', $identity->userId, PDO::PARAM_INT);
        $statement->execute();
        $this->audit($identity->userId, 'media.artwork_override', 'media_item', (string) $itemId, [
            'mime_type' => $mimeType, 'bytes' => strlen($image),
        ]);
        return ['success' => true, 'removed' => false];
    }

    /**
     * Validate an uploaded cover and return its type and bytes.
     *
     * The same rules apply to a track cover and to a playlist cover: a data URL
     * of one of three image types, decoding to a bounded, plausibly sized image.
     *
     * @return array{0:string,1:string} mime type and raw image bytes
     */
    private static function decodeArtwork(mixed $dataUrl): array
    {
        if (!is_string($dataUrl) || strlen($dataUrl) > 900000
            || preg_match('#\Adata:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)\z#D', $dataUrl, $matches) !== 1) {
            throw new BridgeRequestException('Nieprawidłowa okładka.');
        }
        $image = base64_decode($matches[2], true);
        if (!is_string($image) || $image === '' || strlen($image) > 650000) {
            throw new BridgeRequestException('Okładka jest zbyt duża.');
        }
        $info = @getimagesizefromstring($image);
        if (!is_array($info) || ($info[0] ?? 0) < 64 || ($info[1] ?? 0) < 64
            || ($info[0] ?? 0) > 2000 || ($info[1] ?? 0) > 2000) {
            throw new BridgeRequestException('Nieprawidłowe wymiary okładki.');
        }
        // What is stored — and later sent as Content-Type — is what the bytes
        // are, not what the upload called them: a PNG labelled image/jpeg used
        // to be kept, and served, as a JPEG.
        $detected = is_string($info['mime'] ?? null) ? $info['mime'] : '';
        if (!in_array($detected, ['image/jpeg', 'image/png', 'image/webp'], true)) {
            throw new BridgeRequestException('Nieprawidłowa okładka.');
        }
        return [$detected, $image];
    }


    /** @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function saveMetadata(LegacyIdentity $identity, array $payload): array
    {
        $this->assertPermission($identity, 'can_edit_metadata');
        $itemId = self::positiveId($payload['media_item_id'] ?? null);
        // Films need this as much as tracks do — a rip is named by whoever ripped
        // it, and the catalogue is the only place a better name can live, because
        // the file itself is never written to. Same five fields either way; what
        // they are called on screen is the interface's business, not this table's.
        $this->assertItem($identity, $itemId, ['audio', 'video']);
        $values = [];
        foreach (['title' => 512, 'artist' => 512, 'album' => 512, 'year' => 16, 'genre' => 191] as $key => $max) {
            $values[$key] = self::optionalText($payload[$key] ?? null, $max);
        }
        $statement = $this->database->prepare(
            'INSERT INTO media_metadata_overrides
               (media_item_id, title, artist, album, year, genre, updated_by)
             VALUES (:item_id, :title, :artist, :album, :year, :genre, :updated_by)
             ON DUPLICATE KEY UPDATE title = VALUES(title), artist = VALUES(artist), album = VALUES(album),
               year = VALUES(year), genre = VALUES(genre), updated_by = VALUES(updated_by)'
        );
        $statement->execute($values + ['item_id' => $itemId, 'updated_by' => $identity->userId]);
        $this->audit($identity->userId, 'media.metadata_override', 'media_item', (string) $itemId, $values);
        return ['success' => true, 'metadata' => $values];
    }

    /** @return array<string, mixed> */
    public function adminOverview(LegacyIdentity $identity): array
    {
        self::assertAdmin($identity);
        $users = $this->database->query(
            'SELECT id, username, email, role, is_guest, is_active, disabled_at, permission_group_id,
                    email_verified_at, last_login_at, created_at, updated_at
             FROM users ORDER BY username'
        )->fetchAll(PDO::FETCH_ASSOC);
        return ['users' => $users] + $this->indexingStatus($identity)
            + ['settings' => $this->settingsSnapshot(true), 'schema' => $this->schemaVersions(), 'cache_cleaning' => $this->lastCleaning()];
    }

    /**
     * How the last weekly cleaning of the caches went (maintenance.py writes it), null before the first.
     *
     * @return array{at:string,removed:bool,entries:int,bytes:int,refused:bool}|null
     */
    private function lastCleaning(): ?array
    {
        $last = json_decode($this->storedSetting('cache_cleaning_last', ''), true);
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
     * How far the indexer has got: what each source holds, the last scans, and
     * what the metadata worker still has to read.
     *
     * The part of the panel that changes while the operator watches it. The
     * "Indeksowanie" tab asks for it every few seconds, and used to ask for the
     * whole overview — every account and every setting, twenty times a minute —
     * to redraw four counters.
     *
     * @return array{catalog:array<int,array<string,mixed>>,scans:array<int,array<string,mixed>>,metadata:array<string,int>,metadata_failures:array<int,array<string,mixed>>}
     */
    public function indexingStatus(LegacyIdentity $identity): array
    {
        self::assertAdmin($identity);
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
     * A counter says that something failed, not what or why — a damaged file, a
     * codec nothing reads and a missing ffprobe all count the same. Grouped by
     * file, because a file is queued again when it changes and then fails again:
     * the ten failed jobs on this server are five files. `resolved` marks a file a
     * later reading did get through, which the counter still counts.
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
        // Read successfully since? One query for every listed file. Each pattern
        // is a constant prefix of the unique `job_key` (`metadata:<id>:<mtime>`),
        // so it is an index range; the same test correlated per row scanned the
        // whole finished queue once per file — 100 ms for five files.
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
     * What the service wrote down about a failure (told.py): a sentence the page can translate and, after a tab, what it is about.
     *
     * @return array{text:string,detail:string}
     */
    private static function toldNote(string $note): array
    {
        [$text, $detail] = explode("\t", $note, 2) + [1 => ''];
        return ['text' => $text, 'detail' => $detail];
    }

    /**
     * Put failed metadata readings back in the queue: one file's, or every one.
     *
     * The rows are reset the way the worker claims them — `queued`, available
     * now, no lease, no error, attempts back to zero — and keep their ids, so a
     * worker started right after takes them before anything queued later. A file
     * that has left the catalogue is not retried: there is nothing to read. A
     * damaged file will simply fail again, with its reason written anew.
     *
     * @return int how many jobs went back to the queue
     */
    public function retryMetadataJobs(LegacyIdentity $identity, ?int $itemId = null): int
    {
        self::assertAdmin($identity);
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
            $this->audit($identity->userId, 'catalog.metadata_retry', 'media_item',
                $itemId === null ? null : (string) $itemId, ['jobs' => $requeued]);
        }
        return $requeued;
    }

    /** This installation's own mark: an item's number in a file means something only where the file was made. */
    public function installation(): string
    {
        $mark = $this->storedSetting('installation_id', '');
        if ($mark !== '') {
            return $mark;
        }
        // It begins with a letter, so no spreadsheet takes it for a number.
        $this->database->prepare("INSERT IGNORE INTO app_settings (setting_key, setting_value) VALUES ('installation_id', :mark)")
            ->execute(['mark' => 'ms-' . bin2hex(random_bytes(16))]);
        return $this->storedSetting('installation_id', '');
    }

    /**
     * One playlist as a file, carrying identifiers rather than paths.
     *
     * The owner chose identifiers over paths, and the reason is what an exported
     * playlist would otherwise give away: `relative_path` is relative to a media
     * root, but it still spells out how the library is arranged, folder by
     * folder, to anybody the file is ever sent to. An identifier says nothing
     * about the disk and comes back exactly, which is what a backup is for.
     *
     * The trade is deliberate and worth stating plainly: **these files are for
     * this server**. VLC will not play them, because `tryhackx:item:9` is not a
     * location on anybody's disk. Titles and durations travel alongside so the
     * file is still readable by a person.
     *
     * @return array{filename:string,mime_type:string,body:string,count:int}
     */
    public function exportCollection(LegacyIdentity $identity, int $collectionId, string $format): array
    {
        $format = self::enumValue($format, ['m3u', 'xspf']);
        $collection = $this->accessibleCollection($identity, $collectionId);
        $this->assertLibraryAccess($identity, (string) $collection['media_kind']);

        // One statement for the whole list, in the order the list is read in,
        // through the same scope the interface reads it with — so a smart list
        // still exports exactly what it shows. It used to be read back through
        // collectionPage a hundred entries at a time: two statements a page,
        // each evaluating the rules over the whole library again and sorting
        // it to throw all but one page away. It is now one
        // statement, in well under a second.
        $rows = $this->collectionEntries($identity, $collection, PlaylistParser::MAX_ENTRIES);
        $name = self::exportFileName((string) $collection['name'], $format);
        $body = $format === 'xspf'
            ? self::renderXspf((string) $collection['name'], $rows, $this->installation())
            : self::renderM3u($rows, $this->installation());
        $this->audit($identity->userId, 'collection.export', 'user_collection', (string) $collectionId, [
            'format' => $format,
            'entries' => count($rows),
        ]);
        return [
            'filename' => $name,
            'mime_type' => $format === 'xspf' ? 'application/xspf+xml' : 'audio/x-mpegurl',
            'body' => $body,
            'count' => count($rows),
        ];
    }

    /**
     * This account's ratings and favourites as CSV.
     *
     * Its own, and only its own: an export that could name another account's
     * ratings would be a way to read them. media_item_id is what the import
     * reads back; the title and artist columns are there so the file can be
     * opened by a person and still mean something.
     *
     * `$separator` belongs to the reader's country: a Polish spreadsheet puts a
     * file with commas into one column, and takes "4.5" for the fourth of May.
     *
     * @return array{filename:string,mime_type:string,body:string,count:int}
     */
    public function exportRatings(LegacyIdentity $identity, string $format = 'csv', string $separator = 'comma'): array
    {
        $format = self::enumValue($format, ['csv', 'json']);
        $semicolon = self::enumValue($separator, ['comma', 'semicolon']) === 'semicolon';
        // Only libraries the account can still open: a group that has lost the
        // films keeps its film ratings, but they are not read back out as titles.
        $reachable = $this->accessibleRootSql($identity);
        $statement = $this->database->prepare(
            "SELECT ur.media_item_id, ur.rating, ur.favorite, mi.content_fingerprint,
                    COALESCE(mo.title, mi.title, '') AS title,
                    COALESCE(mo.artist, mi.artist, '') AS artist,
                    mi.media_kind
             FROM user_ratings ur
             INNER JOIN media_items mi ON mi.id = ur.media_item_id AND mi.deleted_at IS NULL
             INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
             LEFT JOIN media_metadata_overrides mo ON mo.media_item_id = mi.id
             WHERE ur.user_id = :user_id AND (ur.rating IS NOT NULL OR ur.favorite = 1) AND {$reachable}
             ORDER BY ur.media_item_id
             LIMIT " . PlaylistParser::MAX_ENTRIES
        );
        $statement->execute(['user_id' => $identity->userId]);
        $rows = $statement->fetchAll(PDO::FETCH_ASSOC);

        $this->audit($identity->userId, 'ratings.export', 'user', (string) $identity->userId, [
            'entries' => count($rows),
            'format' => $format,
        ]);

        if ($format === 'json') {
            // JSON keeps the types the data actually has — a rating is a number
            // and a favourite is a boolean — where CSV flattens everything to
            // text and leaves the reader to guess. It is the better format to
            // read back; CSV is the better one to open in a spreadsheet, which
            // is why both are offered rather than one replacing the other.
            $entries = array_map(
                static fn (array $row): array => [
                    'media_item_id' => (int) $row['media_item_id'],
                    // Identifies the file itself, so this row still means
                    // something in an installation that never saw our ids.
                    'fingerprint' => $row['content_fingerprint'] === null ? null : (string) $row['content_fingerprint'],
                    'media_kind' => (string) $row['media_kind'],
                    'title' => (string) $row['title'],
                    'artist' => ((string) $row['artist']) === '' ? null : (string) $row['artist'],
                    'rating' => $row['rating'] === null ? null : (float) $row['rating'],
                    'favorite' => (int) $row['favorite'] === 1,
                ],
                $rows
            );
            $document = [
                // Named and versioned, so an importer can tell this file apart
                // from any other JSON somebody drops on it.
                'format' => 'tryhackx-media-ratings',
                'version' => 1,
                'source' => $this->installation(),
                'exported_at' => gmdate('c'),
                'count' => count($entries),
                'entries' => $entries,
            ];
            return [
                'filename' => 'oceny-' . date('Y-m-d') . '.json',
                'mime_type' => 'application/json; charset=utf-8',
                'body' => json_encode($document, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRETTY_PRINT) . "\n",
                'count' => count($entries),
            ];
        }

        $mark = $this->installation();
        $line = static fn (array $fields): string => implode($semicolon ? ';' : ',', array_map(self::csvField(...), $fields));
        $lines = [$line(['media_item_id', 'fingerprint', 'media_kind', 'title', 'artist', 'rating', 'favorite', 'source'])];
        foreach ($rows as $row) {
            $lines[] = $line([
                (string) $row['media_item_id'],
                (string) ($row['content_fingerprint'] ?? ''),
                (string) $row['media_kind'],
                (string) $row['title'],
                (string) $row['artist'],
                $row['rating'] === null ? '' : number_format((float) $row['rating'], 1, $semicolon ? ',' : '.', ''),
                (int) $row['favorite'] === 1 ? '1' : '0',
                $mark,
            ]);
        }
        return [
            'filename' => 'oceny-' . date('Y-m-d') . '.csv',
            'mime_type' => 'text/csv; charset=utf-8',
            // A BOM, because this file is opened in Excel more often than not and
            // without one every Polish character in it arrives broken.
            'body' => "\xEF\xBB\xBF" . implode("\r\n", $lines) . "\r\n",
            'count' => count($rows),
        ];
    }

    /** @param array<int, array<string, mixed>> $rows */
    private static function renderM3u(array $rows, string $source): string
    {
        $lines = ['#EXTM3U', '#TRYHACKX-SOURCE:' . $source];
        foreach ($rows as $row) {
            $seconds = (int) round(((int) ($row['duration_ms'] ?? 0)) / 1000);
            $label = trim((string) ($row['artist'] ?? '')) !== ''
                ? $row['artist'] . ' - ' . $row['title']
                : (string) $row['title'];
            // Newlines in a title would forge extra entries; nothing else in an
            // EXTINF line can hurt a parser.
            $lines[] = '#EXTINF:' . ($seconds > 0 ? $seconds : -1) . ',' . str_replace(["\r", "\n"], ' ', $label);
            // A comment, so every M3U reader ignores it and ours can use it to
            // find the same file in a library that has never seen our ids.
            if ($row['fingerprint'] !== null) {
                $lines[] = '#TRYHACKX-FINGERPRINT:' . $row['fingerprint'];
            }
            $lines[] = PlaylistParser::ITEM_PREFIX . (int) $row['id'];
        }
        return implode("\n", $lines) . "\n";
    }

    /** @param array<int, array<string, mixed>> $rows */
    private static function renderXspf(string $title, array $rows, string $source): string
    {
        // Some characters may not stand in XML in any form, and one of them in one title made the whole file unreadable.
        $escape = static fn (string $value): string => htmlspecialchars(
            (string) preg_replace('/[^\x{9}\x{A}\x{D}\x{20}-\x{D7FF}\x{E000}-\x{FFFD}\x{10000}-\x{10FFFF}]/u', ' ', $value), ENT_XML1 | ENT_QUOTES, 'UTF-8');
        $parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<playlist version="1" xmlns="http://xspf.org/ns/0/">',
            '  <title>' . $escape($title) . '</title>',
            '  <meta rel="urn:tryhackx:source">' . $source . '</meta>',
            '  <trackList>',
        ];
        foreach ($rows as $row) {
            $parts[] = '    <track>';
            // <identifier> is exactly what XSPF has for "the sender's own id";
            // <location> is deliberately absent, because that is the field that
            // would carry a path.
            $parts[] = '      <identifier>' . PlaylistParser::ITEM_PREFIX . (int) $row['id'] . '</identifier>';
            // <meta> is XSPF's own slot for "something the sender knows"; it is
            // the fingerprint that makes this file mean anything elsewhere.
            if ($row['fingerprint'] !== null) {
                $parts[] = '      <meta rel="urn:tryhackx:fingerprint">' . $row['fingerprint'] . '</meta>';
            }
            $parts[] = '      <title>' . $escape((string) $row['title']) . '</title>';
            if (trim((string) ($row['artist'] ?? '')) !== '') {
                $parts[] = '      <creator>' . $escape((string) $row['artist']) . '</creator>';
            }
            if ((int) ($row['duration_ms'] ?? 0) > 0) {
                $parts[] = '      <duration>' . (int) $row['duration_ms'] . '</duration>';
            }
            $parts[] = '    </track>';
        }
        $parts[] = '  </trackList>';
        $parts[] = '</playlist>';
        return implode("\n", $parts) . "\n";
    }

    /**
     * A CSV field, quoted the way every spreadsheet expects.
     *
     * A cell that begins with `=`, `+`, `-` or `@` is a formula to Excel and
     * LibreOffice, quotes or no quotes, and titles come from file tags — that
     * is, from whoever made the file. Such a cell gets a leading apostrophe,
     * which a spreadsheet shows as text and our own import strips again
     * (PlaylistParser).
     */
    private static function csvField(string $value): string
    {
        $clean = str_replace(["\r", "\n"], ' ', $value);
        if ($clean !== '' && strpbrk($clean[0], "=+-@\t") !== false) {
            $clean = "'" . $clean;
        }
        return '"' . str_replace('"', '""', $clean) . '"';
    }

    /** A download name that survives every filesystem and reveals no path. */
    private static function exportFileName(string $collectionName, string $format): string
    {
        $safe = preg_replace('/[^\p{L}\p{N} _-]+/u', '', $collectionName) ?? '';
        $safe = trim((string) preg_replace('/\s+/u', ' ', $safe));
        if ($safe === '') {
            $safe = 'playlista';
        }
        return mb_substr($safe, 0, 60) . '.' . $format;
    }

    /**
     * The review queue folded up by the folder each work sits in.
     *
     * A cartoon anthology is 515 separate works and a cartoon series is 303, and
     * every one of them is the same decision: they are all Merry Doodles, they
     * are all Krasnale. Clicking that through one card at a time is not review,
     * it is data entry — so the same queue can be read as folders, and a genre
     * set on a folder lands on everything in it.
     *
     * Grouping is by the **top** folder, because that is the level a person
     * thinks in ("this whole shelf is Krasnale"), and the sample titles are there
     * so the choice is made against something concrete rather than a count.
     *
     * @return array<string, mixed>
     */
    public function titleLookupFolders(LegacyIdentity $identity, string $status = 'review'): array
    {
        self::assertAdmin($identity);
        $status = self::enumValue($status, ['review', 'none', 'failed', 'pending', 'all']);
        $where = $status === 'all' ? "mtl.status IN ('review', 'none', 'failed', 'pending')" : 'mtl.status = :status';
        $statement = $this->database->prepare(
            "SELECT SUBSTRING_INDEX(mi.relative_path, '/', 1) AS folder,
                    COUNT(DISTINCT mtl.id) AS works,
                    COUNT(DISTINCT mi.id) AS files,
                    SUBSTRING_INDEX(GROUP_CONCAT(DISTINCT mtl.query_title ORDER BY mtl.id SEPARATOR '\n'), '\n', 4) AS samples
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE {$where}
             GROUP BY folder
             HAVING works > 1
             ORDER BY works DESC
             LIMIT 60"
        );
        if ($status !== 'all') {
            $statement->bindValue(':status', $status, PDO::PARAM_STR);
        }
        $statement->execute();
        $folders = array_map(
            static fn (array $row): array => [
                'folder' => (string) $row['folder'],
                'works' => (int) $row['works'],
                'files' => (int) $row['files'],
                'samples' => array_slice(array_filter(explode("\n", (string) ($row['samples'] ?? ''))), 0, 4),
            ],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
        return ['folders' => $folders, 'genres' => $this->genreDictionary()];
    }

    /**
     * The individual works inside one folder, so years can differ per episode.
     *
     * A shelf shares its genre — every Krasnale episode is animation — but not its
     * year, and a cartoon run spans decades. So the folder sets the genre once
     * and this is what lets a year be typed against the episode it belongs to,
     * without leaving the folder view to find it.
     *
     * @return array<string, mixed>
     */
    public function titleLookupFolderWorks(
        LegacyIdentity $identity,
        string $folder,
        string $status = 'review'
    ): array {
        self::assertAdmin($identity);
        if (trim($folder) === '' || mb_strlen($folder) > 512) {
            throw new BridgeRequestException();
        }
        $status = self::enumValue($status, ['review', 'none', 'failed', 'pending']);
        $statement = $this->database->prepare(
            "SELECT mtl.id, mtl.query_title, mtl.query_year, mtl.item_count,
                    MIN(mi.relative_path) AS sample_path,
                    MAX(mi.release_year) AS current_year
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND SUBSTRING_INDEX(mi.relative_path, '/', 1) = :folder
             GROUP BY mtl.id, mtl.query_title, mtl.query_year, mtl.item_count
             ORDER BY sample_path
             LIMIT 500"
        );
        $statement->execute(['status' => $status, 'folder' => $folder]);
        // A cartoon anthology alone is 515 works, so the list of 500 is cut on
        // a real library; how many there are travels with it.
        $count = $this->database->prepare(
            "SELECT COUNT(DISTINCT mtl.id)
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND SUBSTRING_INDEX(mi.relative_path, '/', 1) = :folder"
        );
        $count->execute(['status' => $status, 'folder' => $folder]);
        $total = (int) $count->fetchColumn();
        return [
            'folder' => $folder,
            'total' => $total,
            'truncated' => $total > 500,
            'works' => array_map(
                static fn (array $row): array => [
                    'id' => (int) $row['id'],
                    'title' => (string) $row['query_title'],
                    'path' => (string) $row['sample_path'],
                    'item_count' => (int) $row['item_count'],
                    'year' => $row['current_year'] === null ? null : (int) $row['current_year'],
                ],
                $statement->fetchAll(PDO::FETCH_ASSOC)
            ),
        ];
    }

    /**
     * Set one genre and year across every unsettled work in a folder.
     *
     * Only the works still waiting are touched: a decision already made by hand
     * is not overruled by a sweep, and neither is a confident automatic match
     * unless it is in the status being swept. Everything written says 'manual',
     * which is what stops the next lookup run from undoing it.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function decideTitleLookupFolder(LegacyIdentity $identity, array $payload): array
    {
        self::assertAdmin($identity);
        $folder = $payload['folder'] ?? null;
        if (!is_string($folder) || trim($folder) === '' || mb_strlen($folder) > 512) {
            throw new BridgeRequestException();
        }
        $status = self::enumValue($payload['status'] ?? 'review', ['review', 'none', 'failed', 'pending']);
        $genreIds = self::genreIdList($payload['genres'] ?? null);
        $year = filter_var(
            $payload['year'] ?? null,
            FILTER_VALIDATE_INT,
            ['options' => ['min_range' => 1888, 'max_range' => 2049]]
        );
        // Years typed against individual works, as {lookup_id: year}. The genre
        // is the folder's; the year usually is not, because a cartoon run spans
        // decades and every episode of it is still animation.
        $perWork = [];
        foreach ((array) ($payload['years'] ?? []) as $lookupId => $value) {
            $id = (int) $lookupId;
            $parsed = filter_var($value, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1888, 'max_range' => 2049]]);
            if ($id > 0 && is_int($parsed)) {
                $perWork[$id] = $parsed;
            }
        }
        if ($genreIds === [] && !is_int($year) && $perWork === []) {
            throw new BridgeRequestException('Wybierz gatunek albo podaj rok.');
        }

        // Which works, and which files under them. One query each rather than a
        // round trip per work: this runs over five hundred of them at a time.
        // The files of a work are all of them, wherever they lie: the decision
        // closes the work, and a copy in another folder would stay without it.
        $statement = $this->database->prepare(
            "SELECT mtl.id AS lookup_id, mi.id AS item_id
             FROM media_title_lookups mtl
             INNER JOIN media_items mi
               ON mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
              AND mi.media_kind = 'video' AND mi.deleted_at IS NULL
             WHERE mtl.status = :status
               AND mtl.source <> 'manual'
               AND EXISTS (SELECT 1 FROM media_items here
                            WHERE here.root_id = mtl.root_id AND here.title_subject_hash = mtl.subject_hash
                              AND here.media_kind = 'video' AND here.deleted_at IS NULL
                              AND SUBSTRING_INDEX(here.relative_path, '/', 1) = :folder)"
        );
        $statement->execute(['status' => $status, 'folder' => $folder]);
        $lookupIds = [];
        $itemIds = [];
        $itemsByLookup = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $lookupIds[(int) $row['lookup_id']] = true;
            $itemIds[(int) $row['item_id']] = true;
            $itemsByLookup[(int) $row['lookup_id']][] = (int) $row['item_id'];
        }
        if ($itemIds === []) {
            throw new BridgeRequestException('W tym folderze nie ma nic do ustawienia.');
        }
        $lookupIds = array_keys($lookupIds);
        $itemIds = array_keys($itemIds);

        $this->database->beginTransaction();
        try {
            foreach (array_chunk($itemIds, 500) as $chunk) {
                $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
                if (is_int($year)) {
                    $this->database
                        ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual'
                                   WHERE id IN ({$placeholders})")
                        ->execute([$year, ...$chunk]);
                }
                // Genres are replaced only by a decision that names some. A
                // decision carrying years alone used to wipe every genre of the
                // folder all the same — and then close each work below as
                // settled by hand, so nothing ever looked them up again.
                if ($genreIds !== []) {
                    $this->database
                        ->prepare("DELETE FROM media_item_genres WHERE media_item_id IN ({$placeholders})")
                        ->execute($chunk);
                    $values = [];
                    $parameters = [];
                    foreach ($chunk as $itemId) {
                        foreach ($genreIds as $genreId) {
                            $values[] = '(?, ?, ' . "'manual'" . ')';
                            $parameters[] = $itemId;
                            $parameters[] = $genreId;
                        }
                    }
                    $this->database
                        ->prepare('INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source) VALUES '
                            . implode(', ', $values))
                        ->execute($parameters);
                }
            }
            // A year typed against one work wins over the folder's, because it
            // was typed later and about something narrower.
            foreach ($perWork as $lookupId => $workYear) {
                $items = $itemsByLookup[$lookupId] ?? [];
                if ($items === []) {
                    continue;
                }
                $placeholders = implode(', ', array_fill(0, count($items), '?'));
                $this->database
                    ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual'
                               WHERE id IN ({$placeholders})")
                    ->execute([$workYear, ...$items]);
            }
            // The works leave the queue when their genre was decided; a year
            // says nothing about the genre, so with years alone they stay.
            foreach ($genreIds === [] ? [] : array_chunk($lookupIds, 500) as $chunk) {
                $placeholders = implode(', ', array_fill(0, count($chunk), '?'));
                $this->database
                    ->prepare("UPDATE media_title_lookups
                               SET status = 'matched', source = 'manual', confidence = 100,
                                   decided_by = ?, decided_at = CURRENT_TIMESTAMP(6)
                               WHERE id IN ({$placeholders})")
                    ->execute([$identity->userId, ...$chunk]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }

        $this->audit($identity->userId, 'catalog.title_lookup_folder', 'media_title_lookup', null, [
            'folder' => $folder,
            'works' => count($lookupIds),
            'files' => count($itemIds),
            'genres' => $genreIds !== [],
        ]);
        return [
            'success' => true,
            'works' => count($lookupIds),
            'files' => count($itemIds),
            // False when only years were given: the works are still in the queue.
            'closed' => $genreIds !== [],
        ];
    }

    /**
     * Works whose genre the lookup could not settle, with what it did find.
     *
     * This is the queue the owner asked for: the matcher writes a genre down by
     * itself only when title, year and runtime agree, and everything short of
     * that lands here instead — with the alternatives it weighed, so that
     * confirming one is a click rather than a search.
     *
     * @return array<string, mixed>
     */
    public function titleLookups(
        LegacyIdentity $identity,
        string $status = 'review',
        int $page = 1,
        int $limit = 25
    ): array {
        self::assertAdmin($identity);
        if ($page < 1 || $page > 10000 || $limit < 1 || $limit > 100) {
            throw new BridgeRequestException();
        }
        $status = self::enumValue($status, ['review', 'none', 'failed', 'matched', 'pending', 'skipped', 'all']);
        $where = $status === 'all' ? '1 = 1' : 'mtl.status = :status';
        $params = $status === 'all' ? [] : ['status' => $status];

        $totals = $this->database->query(
            'SELECT status, COUNT(*) AS entries FROM media_title_lookups GROUP BY status'
        )->fetchAll(PDO::FETCH_ASSOC);
        $counts = [];
        foreach ($totals as $row) {
            $counts[(string) $row['status']] = (int) $row['entries'];
        }

        $countStatement = $this->database->prepare(
            "SELECT COUNT(*) FROM media_title_lookups mtl WHERE {$where}"
        );
        $countStatement->execute($params);
        $total = (int) $countStatement->fetchColumn();

        $statement = $this->database->prepare(
            "SELECT mtl.id, mtl.subject_key, mtl.is_episode, mtl.query_title, mtl.query_year,
                    mtl.status, mtl.external_id, mtl.external_url, mtl.matched_title, mtl.matched_year,
                    mtl.confidence, mtl.item_count, mtl.reasons_json, mtl.candidates_json,
                    mtl.last_error, mtl.checked_at, mtl.decided_at, u.username AS decided_by,
                    -- Where the work actually sits. The subject key alone is a
                    -- bare file name, which nobody can find on a disk once the
                    -- library is a few hundred folders deep.
                    (SELECT MIN(mi.relative_path) FROM media_items mi
                      WHERE mi.root_id = mtl.root_id AND mi.title_subject_hash = mtl.subject_hash
                        AND mi.media_kind = 'video' AND mi.deleted_at IS NULL) AS sample_path
             FROM media_title_lookups mtl
             LEFT JOIN users u ON u.id = mtl.decided_by
             WHERE {$where}
             ORDER BY mtl.confidence DESC, mtl.id ASC
             LIMIT :row_limit OFFSET :row_offset"
        );
        foreach ($params as $name => $value) {
            $statement->bindValue(':' . $name, $value, PDO::PARAM_STR);
        }
        $statement->bindValue(':row_limit', $limit, PDO::PARAM_INT);
        $statement->bindValue(':row_offset', ($page - 1) * $limit, PDO::PARAM_INT);
        $statement->execute();

        // Filmweb's genre numbers and this catalogue's are two different
        // numberings that happen to overlap, and telling them apart is not
        // something a client should be trusted with: read as ours, Filmweb's
        // "Horror" (12) is "Dokumentalny" and its "Dramat" (6) is "Biblijny",
        // which is exactly how the review screen used to mislabel every
        // candidate. So the names are resolved here, once, and what leaves this
        // method carries no foreign identifier to be misread.
        $byFilmweb = [];
        foreach ($this->genreDictionary() as $genre) {
            if ($genre['filmweb_id'] !== null) {
                $byFilmweb[(int) $genre['filmweb_id']] = $genre;
            }
        }

        $entries = array_map(
            static function (array $row) use ($byFilmweb): array {
                $candidates = $row['candidates_json'] === null
                    ? []
                    : (json_decode((string) $row['candidates_json'], true) ?: []);
                foreach ($candidates as $index => $candidate) {
                    if (!is_array($candidate)) {
                        continue;
                    }
                    $named = [];
                    foreach ((array) ($candidate['genre_ids'] ?? []) as $filmwebId) {
                        $match = $byFilmweb[(int) $filmwebId] ?? null;
                        if ($match !== null) {
                            $named[] = ['slug' => $match['slug'], 'name_pl' => $match['name_pl'], 'name_en' => $match['name_en']];
                        }
                    }
                    $candidates[$index]['genres'] = $named;
                }
                $reasons = $row['reasons_json'] === null
                    ? []
                    : (json_decode((string) $row['reasons_json'], true) ?: []);
                return [
                    'id' => (int) $row['id'],
                    'subject' => (string) $row['subject_key'],
                    'path' => (string) ($row['sample_path'] ?? ''),
                    'is_episode' => (int) $row['is_episode'] === 1,
                    'query_title' => (string) $row['query_title'],
                    'query_year' => $row['query_year'] === null ? null : (int) $row['query_year'],
                    'status' => (string) $row['status'],
                    'external_url' => $row['external_url'],
                    'matched_title' => $row['matched_title'],
                    'matched_year' => $row['matched_year'] === null ? null : (int) $row['matched_year'],
                    'confidence' => (int) $row['confidence'],
                    'item_count' => (int) $row['item_count'],
                    'reasons' => is_array($reasons) ? $reasons : [],
                    'candidates' => is_array($candidates) ? $candidates : [],
                    'last_error' => $row['last_error'] === null ? null : self::toldNote((string) $row['last_error']),
                    'checked_at' => $row['checked_at'],
                    'decided_at' => $row['decided_at'],
                    'decided_by' => $row['decided_by'],
                ];
            },
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );

        return [
            'entries' => $entries,
            'page' => $page,
            'limit' => $limit,
            'total' => $total,
            'counts' => $counts,
            'genres' => $this->genreDictionary(),
        ];
    }

    /**
     * Settle one uncertain lookup by hand.
     *
     * Nothing here goes back to Filmweb. Every candidate the matcher weighed was
     * stored with its genres when the lookup ran, so confirming one is a local
     * write — which also means the panel answers instantly and works with the
     * network unplugged.
     *
     * Three decisions are possible: take one of the candidates, clear the work
     * of any external genre ('skipped', for home video and things Filmweb has
     * never heard of), or set the genres by hand.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function decideTitleLookup(LegacyIdentity $identity, array $payload): array
    {
        self::assertAdmin($identity);
        $id = filter_var($payload['id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        if (!is_int($id)) {
            throw new BridgeRequestException();
        }
        $decision = self::enumValue($payload['decision'] ?? 'confirm', ['confirm', 'skip', 'manual']);

        $statement = $this->database->prepare(
            'SELECT id, root_id, subject_hash, is_episode, status, candidates_json FROM media_title_lookups WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $id]);
        $lookup = $statement->fetch(PDO::FETCH_ASSOC);
        if ($lookup === false) {
            throw new CatalogItemNotFoundException('Nie znaleziono takiego dopasowania.');
        }

        if ($decision === 'skip') {
            return $this->settleLookup($identity, $lookup, 'skipped', [], null);
        }

        if ($decision === 'manual') {
            $genreIds = self::genreIdList($payload['genres'] ?? null);
            $year = filter_var($payload['year'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1888, 'max_range' => 2049]]);
            if ($genreIds === [] && !is_int($year)) {
                throw new BridgeRequestException('Wybierz gatunek albo podaj rok.');
            }
            // A year says nothing about the genre: alone it leaves the genres as they are, and the question open.
            return $this->settleLookup($identity, $lookup, $genreIds === [] ? null : 'matched', $genreIds ?: null, is_int($year) ? $year : null);
        }

        $filmwebId = filter_var($payload['filmweb_id'] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        $candidates = $lookup['candidates_json'] === null
            ? []
            : (json_decode((string) $lookup['candidates_json'], true) ?: []);
        $chosen = null;
        foreach (is_array($candidates) ? $candidates : [] as $candidate) {
            if (is_array($candidate) && (int) ($candidate['filmweb_id'] ?? 0) === $filmwebId) {
                $chosen = $candidate;
                break;
            }
        }
        if ($chosen === null) {
            throw new BridgeRequestException('Ta pozycja nie była wśród propozycji.');
        }
        $genreIds = $this->genreIdsForFilmweb(array_map('intval', (array) ($chosen['genre_ids'] ?? [])));
        // The year of a series is the one it began in, and says nothing about an episode of it.
        $year = (int) $lookup['is_episode'] === 1 ? 0 : (int) ($chosen['year'] ?? 0);
        return $this->settleLookup($identity, $lookup, 'matched', $genreIds ?: null, $year > 0 ? $year : null, $chosen);
    }

    /**
     * Write what was decided about a work: on its files, and on the question itself.
     *
     * @param array<string, mixed> $lookup
     * @param string|null $status what becomes of the question; null leaves it open
     * @param array<int, int>|null $genreIds null leaves the genres as they are
     * @param array<string, mixed>|null $chosen the candidate that was confirmed
     * @return array{success:bool,status:string,closed:bool}
     */
    private function settleLookup(LegacyIdentity $identity, array $lookup, ?string $status, ?array $genreIds, ?int $year, ?array $chosen = null): array
    {
        $this->database->beginTransaction();
        try {
            $this->writeItemGenres((int) $lookup['root_id'], (string) $lookup['subject_hash'], $genreIds, $year);
            if ($status !== null) {
                $this->closeLookup((int) $lookup['id'], $status, $identity, $chosen);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'status' => $status ?? (string) $lookup['status'], 'closed' => $status !== null];
    }

    /** @return list<array{id:int,slug:string,name_pl:string,name_en:string}> */
    private function genreDictionary(): array
    {
        $rows = $this->database
            ->query('SELECT id, slug, name_pl, name_en, filmweb_id FROM media_genres ORDER BY name_pl ASC')
            ->fetchAll(PDO::FETCH_ASSOC);
        return array_map(
            static fn (array $row): array => [
                'id' => (int) $row['id'],
                'slug' => (string) $row['slug'],
                'name_pl' => (string) $row['name_pl'],
                'name_en' => (string) $row['name_en'],
                'filmweb_id' => $row['filmweb_id'] === null ? null : (int) $row['filmweb_id'],
            ],
            $rows
        );
    }

    /**
     * @param list<int> $filmwebIds
     * @return list<int>
     */
    private function genreIdsForFilmweb(array $filmwebIds): array
    {
        $filmwebIds = array_values(array_filter($filmwebIds, static fn (int $id): bool => $id > 0));
        if ($filmwebIds === []) {
            return [];
        }
        $placeholders = implode(', ', array_fill(0, count($filmwebIds), '?'));
        $statement = $this->database->prepare(
            "SELECT id FROM media_genres WHERE filmweb_id IN ({$placeholders})"
        );
        $statement->execute($filmwebIds);
        return array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
    }

    /**
     * Put a decided genre set and year onto every file of one work.
     *
     * Written with source 'manual', which is what makes it stick: neither a
     * rescan nor a later lookup may touch a row whose source says a person put
     * it there.
     *
     * @param list<int> $genreIds
     */
    private function writeItemGenres(int $rootId, string $subjectHash, ?array $genreIds, ?int $year): void
    {
        $statement = $this->database->prepare(
            "SELECT id FROM media_items
             WHERE root_id = :root_id AND title_subject_hash = :subject_hash
               AND media_kind = 'video' AND deleted_at IS NULL"
        );
        $statement->bindValue(':root_id', $rootId, PDO::PARAM_INT);
        $statement->bindValue(':subject_hash', $subjectHash, PDO::PARAM_LOB);
        $statement->execute();
        $itemIds = array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN));
        if ($itemIds === []) {
            return;
        }
        $placeholders = implode(', ', array_fill(0, count($itemIds), '?'));
        if ($year !== null) {
            $this->database
                ->prepare("UPDATE media_items SET release_year = ?, release_year_source = 'manual' WHERE id IN ({$placeholders})")
                ->execute([$year, ...$itemIds]);
        }
        if ($genreIds === null) {
            return;
        }
        $this->database
            ->prepare("DELETE FROM media_item_genres WHERE media_item_id IN ({$placeholders})")
            ->execute($itemIds);
        $insert = $this->database->prepare("INSERT IGNORE INTO media_item_genres (media_item_id, genre_id, source) VALUES (?, ?, 'manual')");
        foreach ($itemIds as $itemId) {
            foreach ($genreIds as $genreId) {
                $insert->execute([$itemId, $genreId]);
            }
        }
    }

    /** @param array<string, mixed>|null $chosen */
    private function closeLookup(int $id, string $status, LegacyIdentity $identity, ?array $chosen): void
    {
        $statement = $this->database->prepare(
            'UPDATE media_title_lookups
             SET status = :status, source = :source, confidence = 100,
                 external_id = :external_id, external_url = :external_url,
                 matched_title = :matched_title, matched_year = :matched_year,
                 decided_by = :decided_by, decided_at = CURRENT_TIMESTAMP(6)
             WHERE id = :id'
        );
        $statement->execute([
            'status' => $status,
            'source' => 'manual',
            'external_id' => $chosen === null ? null : (string) ($chosen['filmweb_id'] ?? ''),
            'external_url' => $chosen === null ? null : (string) ($chosen['url'] ?? ''),
            'matched_title' => $chosen === null ? null : (string) ($chosen['title'] ?? ''),
            'matched_year' => $chosen === null ? null : ((int) ($chosen['year'] ?? 0) ?: null),
            'decided_by' => $identity->userId,
            'id' => $id,
        ]);
        $this->audit($identity->userId, 'catalog.title_lookup', 'media_title_lookup', (string) $id, ['status' => $status]);
    }

    /**
     * The audit trail, page by page: who did what, to what, and when.
     *
     * The log has been written since the first milestone but had no reader, so
     * the only way to see it was a SQL client. Filtering happens on indexed
     * columns (actor, then time); the action list is small enough to gather with
     * one grouped query, which also gives the filter its counts.
     *
     * @return array<string, mixed>
     */
    public function activityLog(
        LegacyIdentity $identity,
        string $action = '',
        ?int $actorId = null,
        int $page = 1,
        int $limit = 25
    ): array {
        self::assertAdmin($identity);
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
            'retention_days' => self::AUDIT_RETENTION_DAYS,
        ];
    }

    /**
     * @param array<string, mixed> $payload
     * @param (callable(): void)|null $beforeSecurity called before a change of who may come in and how
     */
    public function saveAdminSettings(LegacyIdentity $identity, array $payload, ?callable $beforeSecurity = null): array
    {
        self::assertAdmin($identity);
        // Every setting is optional: absent means "leave as it is". The panel has
        // two forms on two tabs — library and security — and each used to post a
        // copy of *all* settings taken when its tab was first drawn. Saving one
        // tab after the other had been saved quietly put the other tab's old
        // values back (registration switched itself off again), and a plain
        // admin's library save failed with 403 whenever a super_admin had set a
        // privileged default role, because the library form echoed that field.
        // Each form now sends what it owns, which this contract makes safe.
        $libraryUpdates = [];
        $sorts = self::LIBRARY_SORTS;
        if (array_key_exists('music_sort', $payload)) {
            $libraryUpdates['music_sort'] = self::enumValue($payload['music_sort'], $sorts);
        }
        if (array_key_exists('movies_sort', $payload)) {
            $libraryUpdates['movies_sort'] = self::enumValue($payload['movies_sort'], $sorts);
        }
        if (array_key_exists('account_page_size', $payload)) {
            $libraryUpdates['account_page_size'] = (string) self::boundedNumber($payload['account_page_size'], 10, 100, true);
        }
        if (array_key_exists('compatibility_audio_profile', $payload)) {
            $audioProfiles = ['stereo_low', 'stereo_standard', 'stereo_high', 'surround_aac'];
            $libraryUpdates['compatibility_audio_profile'] = self::enumValue($payload['compatibility_audio_profile'], $audioProfiles);
        }
        if (array_key_exists('compatibility_video_profile', $payload)) {
            $videoProfiles = ['native_copy', 'h264_fallback'];
            $libraryUpdates['compatibility_video_profile'] = self::enumValue($payload['compatibility_video_profile'], $videoProfiles);
        }
        if (array_key_exists('playback_threshold_percent', $payload)) {
            $libraryUpdates['playback_threshold_percent'] = (string) self::boundedNumber($payload['playback_threshold_percent'], 1, 100, true);
        }
        if (array_key_exists('video_buffer_seconds', $payload)) {
            // How far ahead the player loads a film in compatibility mode; 0
            // leaves it to the browser (a few seconds) as before.
            $libraryUpdates['video_buffer_seconds'] = (string) self::boundedNumber($payload['video_buffer_seconds'], 0, 600, true);
        }
        foreach (['title_lookup_enabled', 'cache_cleaning'] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $libraryUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        if (array_key_exists('dock_collapse_desktop', $payload)) {
            if (!is_bool($payload['dock_collapse_desktop'])) {
                throw new BridgeRequestException();
            }
            $libraryUpdates['dock_collapse_desktop'] = $payload['dock_collapse_desktop'] ? '1' : '0';
        }
        if (array_key_exists('audio_cache_gb', $payload)) {
            $libraryUpdates['audio_cache_gb'] = (string) self::boundedNumber($payload['audio_cache_gb'], 0, 1000, true);
        }
        if (array_key_exists('icon_pack', $payload)) {
            $libraryUpdates['icon_pack'] = self::enumValue($payload['icon_pack'], self::ICON_PACKS);
        }
        if (array_key_exists('icon_style', $payload)) {
            $libraryUpdates['icon_style'] = self::enumValue($payload['icon_style'], self::ICON_STYLES);
        }
        // The order and the enabled set travel together: which plugins count as
        // "unknown to this client" is read off the order, so one without the other
        // cannot be interpreted.
        if (array_key_exists('visualizer_order', $payload) || array_key_exists('visualizer_enabled', $payload)) {
            $visualizerIds = self::VISUALIZER_IDS;
            // Accept any subset and fill the rest in canonical order rather than
            // demanding an exact-length list. A browser still running a cached bundle
            // knows fewer plugins than the server does, and an exact match turned that
            // into a save that failed for reasons the operator could not see.
            $visualizerOrder = self::withoutFormerVisualizers($payload['visualizer_order'] ?? null);
            if (!is_array($visualizerOrder) || !array_is_list($visualizerOrder)
                || count(array_unique($visualizerOrder)) !== count($visualizerOrder)
                || array_diff($visualizerOrder, $visualizerIds) !== []) {
                throw new BridgeRequestException();
            }
            $clientKnew = $visualizerOrder;
            foreach ($visualizerIds as $knownId) {
                if (!in_array($knownId, $visualizerOrder, true)) {
                    $visualizerOrder[] = $knownId;
                }
            }
            $visualizerEnabled = self::withoutFormerVisualizers($payload['visualizer_enabled'] ?? null);
            if (!is_array($visualizerEnabled) || !array_is_list($visualizerEnabled)
                || count(array_unique($visualizerEnabled)) !== count($visualizerEnabled)
                || array_diff($visualizerEnabled, $visualizerIds) !== []) {
                throw new BridgeRequestException();
            }
            // A plugin the client never heard of stays enabled instead of being
            // switched off by an older panel that simply could not list it.
            foreach (array_diff($visualizerIds, $clientKnew) as $missingId) {
                if (!in_array($missingId, $visualizerEnabled, true)) {
                    $visualizerEnabled[] = $missingId;
                }
            }
            $libraryUpdates['visualizer_order'] = implode(',', $visualizerOrder);
            $libraryUpdates['visualizer_enabled'] = implode(',', $visualizerEnabled);
        }
        // Absent means "leave unchanged", not "off". A panel that predates these
        // fields must not silently switch registration and the captcha back off
        // every time somebody saves an unrelated setting.
        $securityUpdates = [];
        foreach (['registration_enabled', 'registration_requires_activation',
            'captcha_protect_login', 'captcha_protect_registration', 'guest_links_enabled'] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $securityUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        if (array_key_exists(SessionStore::SETTING, $payload)) {
            $securityUpdates[SessionStore::SETTING] = (string) self::boundedNumber($payload[SessionStore::SETTING], 1, SessionStore::MAXIMUM_DAYS, true);
        }
        if (array_key_exists('captcha_provider', $payload)) {
            if (!in_array($payload['captcha_provider'], CaptchaGuard::providers(), true)) {
                throw new BridgeRequestException();
            }
            $securityUpdates['captcha_provider'] = (string) $payload['captcha_provider'];
        }
        // Every provider keeps its own pair of keys (CaptchaGuard).
        foreach (CaptchaGuard::KEYED_PROVIDERS as $keyed) {
            // Absent means "leave as is" and empty string means "clear it", so an
            // admin can save the form without retyping a secret they cannot read.
            foreach ([CaptchaGuard::siteKeySetting($keyed), CaptchaGuard::secretSetting($keyed)] as $key) {
                if (array_key_exists($key, $payload)) {
                    if (!is_string($payload[$key]) || strlen($payload[$key]) > 191) {
                        throw new BridgeRequestException('Klucz ochrony przed robotami zawiera niedozwolone znaki.');
                    }
                    $securityUpdates[$key] = trim($payload[$key]);
                }
            }
        }
        if (array_key_exists('captcha_login_mode', $payload)) {
            $securityUpdates['captcha_login_mode'] = self::enumValue($payload['captcha_login_mode'], CaptchaGuard::LOGIN_MODES);
        }
        if (array_key_exists('captcha_login_after', $payload)) {
            $securityUpdates['captcha_login_after'] = (string) self::boundedNumber($payload['captcha_login_after'], 1, 50, true);
        }
        if (array_key_exists('captcha_v3_min_score', $payload)) {
            $securityUpdates['captcha_v3_min_score'] = number_format(
                (float) self::boundedNumber($payload['captcha_v3_min_score'], 0, 1, false), 2, '.', ''
            );
        }
        if (array_key_exists('captcha_pow_max_number', $payload)) {
            $securityUpdates['captcha_pow_max_number'] = (string) self::boundedNumber(
                $payload['captcha_pow_max_number'], ProofOfWork::MIN_MAX_NUMBER, ProofOfWork::MAX_MAX_NUMBER, true
            );
        }
        // The step-up ladder (StepUpGuard): two switches, the pass and the block,
        // and three numbers per context. A hard threshold below its soft one is
        // read as the soft one, so a pair always means "ask, then stop".
        foreach (['stepup_enabled', 'stepup_staff_exempt', 'twofa_require_admins'] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $securityUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        $ladderNumbers = ['stepup_pass_minutes' => [1, 1440], 'stepup_block_after' => [1, 100], 'stepup_block_minutes' => [1, 10080]];
        foreach (array_keys(StepUpGuard::DEFAULTS) as $context) {
            $ladderNumbers["stepup_{$context}_soft"] = [1, StepUpGuard::MAX_THRESHOLD];
            $ladderNumbers["stepup_{$context}_hard"] = [1, StepUpGuard::MAX_THRESHOLD];
            $ladderNumbers["stepup_{$context}_window"] = [StepUpGuard::MIN_WINDOW, StepUpGuard::MAX_WINDOW];
        }
        foreach ($ladderNumbers as $key => [$minimum, $maximum]) {
            if (array_key_exists($key, $payload)) {
                $securityUpdates[$key] = (string) self::boundedNumber($payload[$key], $minimum, $maximum, true);
            }
        }
        if ($beforeSecurity !== null && $securityUpdates !== [] && $this->changesSettings($securityUpdates)) {
            $beforeSecurity();
        }
        // Global download quota: a count inside a rolling window of N minutes.
        if (array_key_exists('download_rate_limit', $payload)) {
            $securityUpdates['download_rate_limit'] = (string) self::boundedNumber(
                $payload['download_rate_limit'], 0, 10000, true
            );
        }
        if (array_key_exists('download_rate_window_minutes', $payload)) {
            $securityUpdates['download_rate_window_minutes'] = (string) self::boundedNumber(
                $payload['download_rate_window_minutes'], 1, 10080, true
            );
        }
        // Rights of the built-in groups are edited in the group manager only.

        $this->database->beginTransaction();
        try {
            $setting = $this->database->prepare(
                'INSERT INTO app_settings (setting_key, setting_value) VALUES (:setting_key, :setting_value)
                 ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)'
            );
            foreach ($libraryUpdates + $securityUpdates as $key => $value) {
                $setting->execute(['setting_key' => $key, 'setting_value' => $value]);
            }
            // Never record a raw captcha secret: the ledger would keep it in
            // cleartext even though every read path only reports whether one is set.
            $audited = $payload;
            foreach (array_keys($audited) as $auditedKey) {
                if (str_starts_with((string) $auditedKey, 'captcha_secret_key')) {
                    $audited[$auditedKey] = $audited[$auditedKey] === '' ? '' : '[redacted]';
                }
            }
            $this->audit($identity->userId, 'settings.update', 'application', 'media-server', $audited);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'settings' => $this->settingsSnapshot(true)];
    }

    /**
     * Whether these would change what is in force. A setting nobody has saved yet works by its default.
     *
     * @param array<string, string> $updates
     */
    private function changesSettings(array $updates): bool
    {
        $marks = implode(', ', array_fill(0, count($updates), '?'));
        $statement = $this->database->prepare("SELECT setting_key, setting_value FROM app_settings WHERE setting_key IN ({$marks})");
        $statement->execute(array_keys($updates));
        $stored = $statement->fetchAll(PDO::FETCH_KEY_PAIR);
        $inForce = $this->settingsSnapshot(true);
        foreach ($inForce['stepup_thresholds'] as $context => $numbers) {
            foreach ($numbers as $name => $number) {
                $inForce["stepup_{$context}_{$name}"] = $number;
            }
        }
        foreach ($updates as $key => $value) {
            $default = $inForce[$key] ?? '';
            $current = $stored[$key] ?? match (true) {
                is_bool($default) => $default ? '1' : '0',
                is_float($default) => number_format($default, 2, '.', ''),
                default => (string) $default,
            };
            if ($current !== $value) {
                return true;
            }
        }
        return false;
    }

    private function storedSetting(string $key, string $fallback): string
    {
        $statement = $this->database->prepare('SELECT setting_value FROM app_settings WHERE setting_key = :key LIMIT 1');
        $statement->execute(['key' => $key]);
        $value = $statement->fetchColumn();
        return is_string($value) ? $value : $fallback;
    }

    /**
     * Parse a stored comma separated list into recognised identifiers only.
     *
     * @return array<int, string>
     */
    private static function knownVisualizers(string $stored): array
    {
        if ($stored === '') {
            return [];
        }
        $seen = [];
        foreach (explode(',', $stored) as $candidate) {
            $candidate = trim($candidate);
            if (in_array($candidate, self::FORMER_INTERNAL_VISUALIZERS, true)) {
                $candidate = 'internal';
            }
            if ($candidate !== '' && in_array($candidate, self::VISUALIZER_IDS, true) && !in_array($candidate, $seen, true)) {
                $seen[] = $candidate;
            }
        }
        return $seen;
    }

    /**
     * A posted list with the former internal ids folded into 'internal' (first place wins),
     * anything that is not a list of strings handed back unchanged for the checks to refuse.
     */
    private static function withoutFormerVisualizers(mixed $ids): mixed
    {
        if (!is_array($ids) || !array_is_list($ids)) {
            return $ids;
        }
        $folded = [];
        foreach ($ids as $id) {
            if (!is_string($id)) {
                return $ids;
            }
            if (in_array($id, self::REMOVED_VISUALIZERS, true)) {
                continue;
            }
            $id = in_array($id, self::FORMER_INTERNAL_VISUALIZERS, true) ? 'internal' : $id;
            if (!in_array($id, $folded, true)) {
                $folded[] = $id;
            }
        }
        return $folded;
    }

    /**
     * The application settings as the interface reads them.
     *
     * Every signed-in client receives this with its session, so it never holds
     * a secret; `$forOperator` adds what only the panel needs — the public keys
     * of every captcha provider, which secrets are set, the step-up and 2FA
     * settings.
     *
     * @return array<string, mixed>
     */
    public function settingsSnapshot(bool $forOperator = false): array
    {
        $defaultVisualizerOrder = self::VISUALIZER_IDS;
        $settings = ['music_sort' => 'path_asc', 'movies_sort' => 'title_asc', 'account_page_size' => 20,
            'compatibility_audio_profile' => 'stereo_standard', 'compatibility_video_profile' => 'native_copy',
            'playback_threshold_percent' => 15, 'video_buffer_seconds' => 60,
            'visualizer_order' => $defaultVisualizerOrder,
            'visualizer_enabled' => $defaultVisualizerOrder,
            'registration_enabled' => false, 'registration_requires_activation' => true,
            SessionStore::SETTING => SessionStore::DEFAULT_DAYS,
            'captcha_provider' => 'none', 'captcha_site_key' => '',
            'captcha_protect_login' => false, 'captcha_protect_registration' => true,
            // Never the secret itself: every signed-in client can read this.
            'captcha_secret_configured' => false,
            'captcha_login_mode' => 'after', 'captcha_login_after' => CaptchaGuard::DEFAULT_LOGIN_AFTER,
            'download_rate_limit' => 0, 'download_rate_window_minutes' => 60,
            // The player's collapse control is a phone affordance by default.
            'dock_collapse_desktop' => false,
            // Links that work without an account are off until somebody turns
            // them on: the safe default for anything that reaches outside the
            // house is "not yet".
            'guest_links_enabled' => false,
            // Genres and years come from there, so it is on until somebody minds.
            'title_lookup_enabled' => true,
            'cache_cleaning' => true,
            // Room for music turned into what browsers play (src/media_server/audio.py); 0 turns nothing.
            'audio_cache_gb' => 10,
            // Font Awesome Free unless an administrator picks an installed Pro style.
            'icon_pack' => 'free', 'icon_style' => 'classic-solid'];
        $securityRows = [];
        foreach ($this->database->query('SELECT setting_key, setting_value FROM app_settings')->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $key = (string) ($row['setting_key'] ?? '');
            if (str_starts_with($key, 'captcha_') || str_starts_with($key, 'stepup_') || str_starts_with($key, 'twofa_')) {
                // Read through the classes that own them (below), never echoed raw:
                // among them are the providers' secrets.
                $securityRows[$key] = (string) $row['setting_value'];
                if ($key !== 'captcha_protect_registration' && $key !== 'captcha_provider') {
                    continue;
                }
            }
            if ($key === 'music_sort' || $key === 'movies_sort') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, self::LIBRARY_SORTS, true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'account_page_size') {
                $settings[$key] = max(10, min(100, (int) $row['setting_value']));
            } elseif ($key === 'playback_threshold_percent') {
                $settings[$key] = max(1, min(100, (int) $row['setting_value']));
            } elseif ($key === 'video_buffer_seconds') {
                $settings[$key] = max(0, min(600, (int) $row['setting_value']));
            } elseif ($key === 'audio_cache_gb') {
                $settings[$key] = max(0, min(1000, (int) $row['setting_value']));
            } elseif ($key === 'compatibility_audio_profile') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, ['stereo_low', 'stereo_standard', 'stereo_high', 'surround_aac'], true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'compatibility_video_profile') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, ['native_copy', 'h264_fallback'], true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'visualizer_order') {
                // Keep what is recognised, drop what is not and append anything
                // missing. Rejecting the whole value over one unknown entry is
                // what hid newly added plugins from the client.
                $candidate = self::knownVisualizers((string) $row['setting_value']);
                foreach ($defaultVisualizerOrder as $knownId) {
                    if (!in_array($knownId, $candidate, true)) {
                        $candidate[] = $knownId;
                    }
                }
                $settings[$key] = $candidate;
                $storedOrder = self::knownVisualizers((string) $row['setting_value']);
            } elseif ($key === 'visualizer_enabled') {
                $settings[$key] = self::knownVisualizers((string) $row['setting_value']);
                $storedEnabled = true;
            } elseif (in_array($key, ['registration_enabled', 'registration_requires_activation',
                'captcha_protect_registration', 'dock_collapse_desktop',
                'guest_links_enabled', 'title_lookup_enabled', 'cache_cleaning'], true)) {
                $settings[$key] = (string) $row['setting_value'] === '1';
            } elseif ($key === 'download_rate_limit') {
                $settings[$key] = max(0, min(10000, (int) $row['setting_value']));
            } elseif ($key === 'download_rate_window_minutes') {
                $settings[$key] = max(1, min(10080, (int) $row['setting_value']));
            } elseif ($key === 'captcha_provider') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, CaptchaGuard::providers(), true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === SessionStore::SETTING) {
                $settings[$key] = SessionStore::days($row['setting_value']);
            } elseif ($key === 'icon_pack' || $key === 'icon_style') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, $key === 'icon_pack' ? self::ICON_PACKS : self::ICON_STYLES, true)) {
                    $settings[$key] = $candidate;
                }
            } elseif (array_key_exists($key, $settings)) {
                $settings[$key] = (string) $row['setting_value'];
            }
        }
        // Captcha, as CaptchaGuard reads it, so the panel shows exactly what the
        // bridge will do. Whether a secret is set — never the secret.
        $guard = new CaptchaGuard($securityRows);
        $settings['captcha_site_key'] = $guard->siteKey();
        $settings['captcha_secret_configured'] = in_array($guard->provider(), CaptchaGuard::KEYED_PROVIDERS, true)
            && ($securityRows[CaptchaGuard::secretSetting($guard->provider())] ?? '') !== '';
        $settings['captcha_login_mode'] = $guard->loginMode();
        $settings['captcha_login_after'] = $guard->loginAfter();
        $settings['captcha_protect_login'] = $guard->loginMode() === 'always';
        if ($forOperator) {
            $settings['captcha_site_keys'] = [];
            $settings['captcha_secrets_configured'] = [];
            foreach (CaptchaGuard::KEYED_PROVIDERS as $keyed) {
                $settings['captcha_site_keys'][$keyed] = $guard->siteKey($keyed);
                $settings['captcha_secrets_configured'][$keyed] = ($securityRows[CaptchaGuard::secretSetting($keyed)] ?? '') !== '';
            }
            $settings['captcha_v3_min_score'] = $guard->minScore();
            $settings['captcha_pow_max_number'] = ProofOfWork::clampMaxNumber($securityRows['captcha_pow_max_number'] ?? null);
            $ladder = new StepUpGuard($this->database, $securityRows);
            $settings['stepup_enabled'] = $ladder->enabled();
            $settings['stepup_staff_exempt'] = $ladder->staffExempt();
            $settings['stepup_pass_minutes'] = intdiv($ladder->passSeconds(), 60);
            $settings['stepup_block_after'] = $ladder->blockAfter();
            $settings['stepup_block_minutes'] = $ladder->blockMinutes();
            $settings['stepup_thresholds'] = [];
            foreach (array_keys(StepUpGuard::DEFAULTS) as $context) {
                $settings['stepup_thresholds'][$context] = $ladder->thresholds($context);
            }
            $settings['twofa_require_admins'] = ($securityRows['twofa_require_admins'] ?? '0') === '1';
        }
        // A plugin no saved order has ever listed is new to this install, not
        // switched off by anybody: it arrives enabled, the same rule the save
        // path applies to plugins an older panel did not know. (AVS was the
        // exception while it was a test version; since 08.11.2026 it is not.)
        if (isset($storedOrder, $storedEnabled)) {
            foreach (self::VISUALIZER_IDS as $visualizerId) {
                if (!in_array($visualizerId, $storedOrder, true)
                    && !in_array($visualizerId, $settings['visualizer_enabled'], true)) {
                    $settings['visualizer_enabled'][] = $visualizerId;
                }
            }
        }
        return $settings;
    }

    /** @param array<string, mixed> $payload */
    public function createUser(LegacyIdentity $identity, array $payload): array
    {
        self::assertAdmin($identity);
        $username = self::username($payload['username'] ?? null);
        $password = self::password($payload['password'] ?? null);
        $passwordConfirm = $payload['password_confirm'] ?? null;
        if (!is_string($passwordConfirm) || !hash_equals($password, $passwordConfirm)) {
            throw new BridgeRequestException('Hasła nie są identyczne.');
        }
        $role = self::role($payload['role'] ?? 'user');
        if ($role !== 'user' && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może tworzyć administratorów.');
        }
        $groups = new PermissionGroups($this->database);
        // The group is the single source of truth; the guest flag mirrors it. A
        // legacy panel sending only is_guest still lands in the right system group.
        $groupId = $this->requestedGroupId($groups, $payload, null);
        if ($groupId === null) {
            $groupId = $groups->systemGroupId(
                ($payload['is_guest'] ?? false) === true ? PermissionGroups::GUEST_SLUG : PermissionGroups::USER_SLUG
            );
        }
        $isGuest = $this->guardGuestGroup($groups, $groupId, $role);
        // An account created by hand from the panel has no e-mail to confirm and the
        // operator vouches for it, so it is opened outright — otherwise login() would
        // refuse it under registration_requires_activation until a second manual step.
        $statement = $this->database->prepare(
            'INSERT INTO users (username, password_hash, role, is_guest, is_active, permission_group_id, email_verified_at)
             VALUES (:username, :password_hash, :role, :is_guest, 1, :permission_group_id, CURRENT_TIMESTAMP(6))'
        );
        try {
            $statement->execute([
                'username' => $username,
                'password_hash' => password_hash($password, PASSWORD_DEFAULT),
                'role' => $role,
                'is_guest' => (int) $isGuest,
                'permission_group_id' => $groupId,
            ]);
        } catch (\PDOException $error) {
            if (($error->errorInfo[1] ?? null) === 1062) {
                throw new BridgeRequestException('Konto o tej nazwie już istnieje.');
            }
            throw $error;
        }
        $id = (int) $this->database->lastInsertId();
        $this->audit($identity->userId, 'user.create', 'user', (string) $id, [
            'username' => $username, 'role' => $role, 'permission_group_id' => $groupId,
        ]);
        return ['success' => true, 'id' => $id];
    }

    /**
     * @param array<string, mixed> $payload
     * @return array{success:true,id:int,groups:array<int, array<string, mixed>>}
     */
    public function saveGroup(LegacyIdentity $identity, array $payload): array
    {
        self::assertAdmin($identity);
        $groups = new PermissionGroups($this->database);
        $before = array_column($groups->all(), null, 'id');
        $id = $groups->save($payload);
        $all = $groups->all();
        $saved = array_column($all, null, 'id')[$id];
        $was = $before[$id] ?? [];
        unset($saved['members'], $was['members']);
        $changes = [];
        foreach ($saved as $name => $value) {
            if (($was[$name] ?? null) !== $value) {
                $changes[$name] = $was === [] ? $value : ['from' => $was[$name] ?? null, 'to' => $value];
            }
        }
        if ($changes !== []) {
            $this->audit($identity->userId, $was === [] ? 'group.create' : 'group.update', 'group', (string) $id, $was === [] ? ['name' => $saved['name']] : $changes);
        }
        return ['success' => true, 'id' => $id, 'groups' => $all];
    }

    /** @return array{success:true,groups:array<int, array<string, mixed>>} */
    public function deleteGroup(LegacyIdentity $identity, int $id, ?int $replacementId): array
    {
        self::assertAdmin($identity);
        $groups = new PermissionGroups($this->database);
        $group = array_column($groups->all(), null, 'id')[$id] ?? null;
        $groups->delete($id, $replacementId);
        $this->audit($identity->userId, 'group.delete', 'group', (string) $id, [
            'name' => $group['name'] ?? '', 'members_moved' => $group['members'] ?? 0, 'moved_to' => $replacementId,
        ]);
        return ['success' => true, 'groups' => $groups->all()];
    }

    /**
     * Group id from a payload, validated; null when absent or explicitly cleared.
     *
     * @param array<string, mixed> $payload
     */
    private function requestedGroupId(PermissionGroups $groups, array $payload, ?int $fallback): ?int
    {
        if (!array_key_exists('permission_group_id', $payload)) {
            return $fallback;
        }
        $groupId = $payload['permission_group_id'];
        if ($groupId === null || $groupId === '') {
            return null;
        }
        $groupId = filter_var($groupId, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        if (!is_int($groupId) || !$groups->exists($groupId)) {
            throw new BridgeRequestException('Nieprawidłowa grupa uprawnień.');
        }
        return $groupId;
    }

    /**
     * Guest flag implied by a group; privileged roles may not join the guest group,
     * because the flag would silently strip their administrative rights.
     */
    private function guardGuestGroup(PermissionGroups $groups, ?int $groupId, string $role): bool
    {
        $isGuest = $groupId !== null && $groups->slugOf($groupId) === PermissionGroups::GUEST_SLUG;
        if ($isGuest && in_array($role, ['admin', 'super_admin'], true)) {
            throw new BridgeRequestException('Administrator nie może należeć do grupy gości.');
        }
        return $isGuest;
    }

    /**
     * May this operator act on that account's security (reset its 2FA)?
     * The same rule as every other change to an account: administrators'
     * accounts answer to a super_admin only.
     */
    public function assertManageableUser(LegacyIdentity $identity, int $userId): void
    {
        self::assertAdmin($identity);
        $statement = $this->database->prepare('SELECT role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $role = $statement->fetchColumn();
        if (!is_string($role)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // Never one's own: the account page takes the second factor off with
        // the password and a code, and the panel must not be the way round
        // both — a borrowed administrator session would need neither.
        if ($userId === $identity->userId) {
            throw new BridgeRequestException(
                'Własną weryfikację dwuetapową wyłącza się w zakładce „Moje konto” — hasłem i kodem.'
            );
        }
        if (in_array($role, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
    }

    /**
     * An entry in the audit trail for something decided outside this class
     * (two-factor changes in the bridge).
     *
     * @param array<string, mixed>|null $details
     */
    public function auditEvent(?int $actor, string $action, string $targetType, ?string $targetId, ?array $details = null): void
    {
        $this->audit($actor, $action, $targetType, $targetId, $details);
    }

    /**
     * Delete an account with everything that is its own (the owner's decision of
     * 12.11.2026). Asked with `dry_run` first, it only counts what would go, so
     * the panel can say it before anybody types the account's name.
     *
     * What goes: the account; its ratings and favourites (averages are computed
     * from what is left, so they change at once); its playlists with their tracks,
     * covers, the votes they got and the guest links to them; its own guest links,
     * playback history and positions, queues, sessions (signed out everywhere),
     * second factor, activation links, digest, visualizer favourites, dismissed
     * suggestions, download history, pending archives, imports, and the step-up
     * and sign-in counters kept under its name. Most of it follows the account by
     * its foreign keys (ON DELETE CASCADE); what names the account without a key
     * the database could follow is deleted here first.
     *
     * What stays: the catalogue's play totals (they name nobody), catalogue edits
     * the account made (theirs is the catalogue's now; the author reference is
     * cleared, ON DELETE SET NULL), and the audit trail — the record of what was
     * done, this deletion included; entries by the account lose their author.
     *
     * The rules are those of every other change to an account: administrators'
     * accounts answer to a super_admin only, and nobody deletes their own — which
     * is also what keeps an installation from losing its last super_admin.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function deleteUser(LegacyIdentity $identity, array $payload, ?callable $forgetMail = null): array
    {
        self::assertAdmin($identity);
        $userId = self::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare('SELECT id, username, email, role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        if ($userId === $identity->userId) {
            throw new BridgeRequestException('Własnego konta nie można usunąć.');
        }
        if (in_array((string) $target['role'], ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $username = (string) $target['username'];
        $counts = $this->accountFootprint($userId);
        if (($payload['dry_run'] ?? false) === true) {
            return ['success' => true, 'username' => $username, 'removes' => $counts];
        }
        $typed = $payload['confirm_username'] ?? null;
        if (!is_string($typed) || !hash_equals($username, trim($typed))) {
            throw new BridgeRequestException('Wpisz nazwę konta, aby potwierdzić usunięcie.');
        }
        $this->database->beginTransaction();
        try {
            // A guest link names its target by kind and id, with no key to follow:
            // the links to this account's playlists go before the playlists do.
            $this->database->prepare(
                "DELETE gl FROM guest_links gl
                   INNER JOIN user_collections uc ON uc.id = gl.target_id
                  WHERE gl.target_kind = 'collection' AND uc.user_id = :user_id"
            )->execute(['user_id' => $userId]);
            // Counters kept under a subject string or the account's name.
            $this->database->prepare('DELETE FROM stepup_counters WHERE subject = :subject')
                ->execute(['subject' => 'u:' . $userId]);
            $this->database->prepare('DELETE FROM stepup_subjects WHERE subject = :subject OR user_id = :user_id')
                ->execute(['subject' => 'u:' . $userId, 'user_id' => $userId]);
            $this->database->prepare('DELETE FROM auth_attempts WHERE identifier IN (:username, :user_key, :email)')
                ->execute(['username' => $username, 'user_key' => 'user:' . $userId, 'email' => (string) $target['email']]);
            // Everything else that is the account's own follows it by its keys.
            $this->database->prepare('DELETE FROM users WHERE id = :user_id')->execute(['user_id' => $userId]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        if ($forgetMail !== null && is_string($target['email']) && $target['email'] !== '') {
            $forgetMail($target['email']);
        }
        $this->audit($identity->userId, 'user.delete', 'user', (string) $userId, [
            'username' => $username,
            'removed' => $counts,
        ]);
        return ['success' => true, 'username' => $username, 'removed' => $counts];
    }

    /**
     * What deleting an account takes with it, counted — the numbers the panel
     * shows before the name is typed and the audit trail keeps after.
     *
     * @return array<string, int>
     */
    private function accountFootprint(int $userId): array
    {
        $statement = $this->database->prepare(
            'SELECT
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :ratings_user AND rating IS NOT NULL) AS ratings,
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :favorites_user AND favorite = 1) AS favorites,
               (SELECT COUNT(*) FROM user_collections WHERE user_id = :collections_user) AS collections,
               (SELECT COUNT(*) FROM user_collection_ratings WHERE user_id = :votes_user) AS collection_votes,
               (SELECT COUNT(*) FROM playback_stats WHERE user_id = :history_user) AS history,
               (SELECT COUNT(*) FROM guest_links WHERE created_by = :links_user) AS guest_links,
               (SELECT COUNT(*) FROM user_sessions WHERE user_id = :sessions_user) AS sessions'
        );
        $statement->execute([
            'ratings_user' => $userId,
            'favorites_user' => $userId,
            'collections_user' => $userId,
            'votes_user' => $userId,
            'history_user' => $userId,
            'links_user' => $userId,
            'sessions_user' => $userId,
        ]);
        $row = $statement->fetch(PDO::FETCH_ASSOC) ?: [];
        $counts = [];
        foreach (['ratings', 'favorites', 'collections', 'collection_votes', 'history', 'guest_links', 'sessions'] as $key) {
            $counts[$key] = (int) ($row[$key] ?? 0);
        }
        return $counts;
    }

    /**
     * Open a pending account by hand, from the panel.
     *
     * Sets both flags sign-in checks — is_active and email_verified_at — and
     * consumes any outstanding activation links so a stale mail cannot be
     * replayed after the operator already vouched for the account.
     *
     * @param array<string, mixed> $payload
     */
    public function activateUser(LegacyIdentity $identity, array $payload): array
    {
        self::assertAdmin($identity);
        $userId = self::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare(
            'SELECT id, role, email_verified_at, disabled_at FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // The same rule updateUser() keeps: a privileged account answers to a
        // super_admin only. Without it a plain admin could switch back on an
        // administrator the super_admin had just switched off.
        if (in_array((string) $target['role'], ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $this->database->beginTransaction();
        try {
            // The operator vouching for an account is also the one way back
            // from "disabled": the block is lifted here, never by a mailed link.
            $this->database->prepare(
                'UPDATE users SET is_active = 1, disabled_at = NULL,
                        email_verified_at = COALESCE(email_verified_at, CURRENT_TIMESTAMP(6))
                 WHERE id = :id'
            )->execute(['id' => $userId]);
            $this->database->prepare(
                'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6)
                 WHERE user_id = :id AND purpose = :purpose AND consumed_at IS NULL'
            )->execute(['id' => $userId, 'purpose' => 'activation']);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        $this->audit($identity->userId, 'user.activate', 'user', (string) $userId, [
            'was_pending' => $target['email_verified_at'] === null,
            'was_disabled' => $target['disabled_at'] !== null,
        ]);
        return ['success' => true];
    }

    /**
     * @param array<string, mixed> $payload
     * @param (callable(): void)|null $beforeAccess called before a change of the role or the password
     */
    public function updateUser(LegacyIdentity $identity, array $payload, ?callable $beforeAccess = null): array
    {
        self::assertAdmin($identity);
        $userId = self::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare(
            'SELECT id, role, permission_group_id, is_active, disabled_at, email, email_verified_at
               FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // Any privileged account may only be edited by a super_admin. Checking
        // the TARGET's current role (not just the submitted one) stops a plain
        // admin from demoting a peer to 'user' and resetting their password —
        // the account-takeover path the previous guard missed.
        $currentRole = (string) ($target['role'] ?? 'user');
        if (in_array($currentRole, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $role = self::role($payload['role'] ?? $currentRole);
        // Enforce the super_admin requirement only when the role actually
        // changes, so a non-super admin can still save unrelated edits.
        if ($role !== $currentRole && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może zmieniać role administratorów.');
        }
        // Nobody changes their own role: a superadministrator demoting
        // themselves by a slip of the select could leave the installation with
        // none, and only the database could make another.
        if ($userId === $identity->userId && $role !== $currentRole) {
            throw new BridgeRequestException('Własnej roli nie można zmienić — robi to inny superadministrator.');
        }
        [$active, $disabled] = self::requestedAccountState($target, $payload);
        if ($userId === $identity->userId && ($disabled || !$active)) {
            throw new BridgeRequestException('Nie można wyłączyć własnego konta.');
        }
        $newlyDisabled = $disabled && $target['disabled_at'] === null;
        $password = $payload['password'] ?? null;
        if ($password !== null) {
            // One's own password changes on the account page, which asks for
            // the current one; here a borrowed session would set it unasked.
            if ($userId === $identity->userId) {
                throw new BridgeRequestException('Własne hasło zmienia się w zakładce „Moje konto” — z podaniem obecnego.');
            }
            $password = self::password($password);
            $passwordConfirm = $payload['password_confirm'] ?? null;
            if (!is_string($passwordConfirm) || !hash_equals($password, $passwordConfirm)) {
                throw new BridgeRequestException('Hasła nie są identyczne.');
            }
        }
        if ($beforeAccess !== null && ($password !== null || $role !== $currentRole)) {
            $beforeAccess();
        }
        $groups = new PermissionGroups($this->database);
        // Absent leaves the assignment alone; an explicit null puts the account
        // back into the system user group. The guest flag always mirrors the group.
        $currentGroupId = $target['permission_group_id'] === null ? null : (int) $target['permission_group_id'];
        $groupId = $this->requestedGroupId($groups, $payload, $currentGroupId)
            ?? $groups->systemGroupId(PermissionGroups::USER_SLUG);
        $guest = $this->guardGuestGroup($groups, $groupId, $role);
        $sql = 'UPDATE users SET role = :role, is_active = :active, is_guest = :guest,
                permission_group_id = :permission_group_id,
                disabled_at = IF(:disabled = 1, COALESCE(disabled_at, CURRENT_TIMESTAMP(6)), NULL)';
        $params = [
            'role' => $role,
            'active' => (int) $active,
            'guest' => (int) $guest,
            'permission_group_id' => $groupId,
            'disabled' => (int) $disabled,
            'id' => $userId,
        ];
        if ($password !== null) {
            $sql .= ', password_hash = :password_hash';
            $params['password_hash'] = password_hash($password, PASSWORD_DEFAULT);
        }
        $sql .= ' WHERE id = :id';
        $this->database->beginTransaction();
        try {
            $this->database->prepare($sql)->execute($params);
            if ($password !== null || $newlyDisabled) {
                AccountGateway::voidMailedLinks($this->database, $userId);
                $this->database->prepare(
                    'UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6), revoked_by = :actor
                      WHERE user_id = :user AND revoked_at IS NULL'
                )->execute(['actor' => $identity->userId, 'user' => $userId]);
            }
            $this->audit($identity->userId, 'user.update', 'user', (string) $userId, [
                'role' => $role, 'is_active' => $active, 'disabled' => $disabled, 'permission_group_id' => $groupId,
                'password_changed' => $password !== null,
            ]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'is_active' => $active, 'disabled' => $disabled];
    }

    /**
     * What the operator's save asks the account to become: [is_active, disabled].
     *
     * Three states, two of which used to be one: active; pending (waiting for
     * its activation link); disabled (switched off by an operator). The panel
     * sends `is_active` from its checkbox, which reads unticked for a pending
     * account too, so an unticked box means "disable" only for an account that
     * was active — saving a pending account's group must not block it. Blocking
     * a pending account is asked for explicitly, with `disabled: true`; lifting
     * a block returns the account to where it stood: active when its address is
     * confirmed or it has none, pending otherwise. Absent fields keep the state.
     *
     * @param array<string, mixed> $target
     * @param array<string, mixed> $payload
     * @return array{0: bool, 1: bool}
     */
    private static function requestedAccountState(array $target, array $payload): array
    {
        $active = $payload['is_active'] ?? null;
        $disable = $payload['disabled'] ?? null;
        if (($active !== null && !is_bool($active)) || ($disable !== null && !is_bool($disable))) {
            throw new BridgeRequestException();
        }
        $wasDisabled = $target['disabled_at'] !== null;
        $wasActive = (int) $target['is_active'] === 1;
        if ($disable === true || ($active === false && $wasActive)) {
            return [false, true];
        }
        if ($wasDisabled && ($disable === false || $active === true)) {
            $confirmed = $target['email_verified_at'] !== null || $target['email'] === null;
            return [$confirmed, false];
        }
        if ($wasDisabled) {
            return [false, true];
        }
        return [$active === true ? true : $wasActive, false];
    }

    /** @return array<string, mixed> */
    private function ownedCollection(LegacyIdentity $identity, int $collectionId): array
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
    private function accessibleCollection(LegacyIdentity $identity, int $collectionId): array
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
            $this->assertPermission($identity, 'can_browse_collections');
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
     * Counts, plays and the rating average do not depend on who is asking, so this
     * skips the per-item projection the single-list query needs and reads only the
     * aggregates. The kind filter follows each list's own media_kind. The average
     * here is over the *tracks* — the list's own stars come from
     * collectionRatings and are nobody's average but the voters'.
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
               LEFT JOIN (
                    SELECT media_item_id, AVG(rating) AS avg_rating, COUNT(rating) AS rating_count
                      FROM user_ratings
                     WHERE rating IS NOT NULL
                     GROUP BY media_item_id
               ) ra ON ra.media_item_id = mi.id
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
     * A rule-based list needs its own filter and is handled one at a time by
     * collectionPreviewCandidates; a manual list only needs its own rows, so all
     * of them are ranked together and cut at PREVIEW_CANDIDATES per list.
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

    private function collectionStatistics(LegacyIdentity $identity, array $collection): array
    {
        $rules = $collection['rules'] ?? null;
        [$join, $filter, $params] = self::collectionScopeSql($collection, is_array($rules) ? $rules : null);
        // The three aggregates are read straight off the joins; the full item
        // projection (and its JSON columns) used to be built only to be summed.
        $sql = 'SELECT COUNT(*) AS item_count,
                       COALESCE(SUM(COALESCE(mpt.play_count, 0)), 0) AS total_play_count,
                       COALESCE(SUM(COALESCE(ra.rating_count, 0)), 0) AS items_rating_count,
                       CASE WHEN COALESCE(SUM(COALESCE(ra.rating_count, 0)), 0) = 0 THEN 0
                            ELSE SUM(COALESCE(ra.avg_rating, 0) * COALESCE(ra.rating_count, 0))
                                 / SUM(COALESCE(ra.rating_count, 0))
                       END AS items_avg_rating';
        $statement = $this->database->prepare($sql . self::collectionItemFrom($join, false, $sql . $filter) . $filter);
        self::bindIdentity($statement, $identity);
        self::bindParams($statement, $params);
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
     * Whose rating a playlist's queue shows.
     *
     * Not a smart-list rule: a rule says which items are on the list, this says
     * how the list is drawn, so it lives in its own column and applies to manual
     * lists too. `owner` is the author, `viewer` is whoever is listening — two
     * values rather than one "own", because "own" would name a different person
     * depending on who is reading, and both readings are wanted. Anything absent
     * stays `inherit`, which is "do what the listening account has set".
     */
    private static function queueRatingMode(mixed $value): string
    {
        return $value === null
            ? 'inherit'
            : self::enumValue($value, ['inherit', 'owner', 'viewer', 'average', 'none']);
    }

    /** Whose favourite marks a playlist's queue shows; see queueRatingMode. */
    private static function queueFavoriteMode(mixed $value): string
    {
        return $value === null
            ? 'inherit'
            : self::enumValue($value, ['inherit', 'owner', 'viewer', 'none']);
    }

    /** @return array<string, mixed>|null */
    private static function collectionRules(mixed $value): ?array
    {
        if ($value === null) {
            return null;
        }
        if (!is_array($value) || array_is_list($value)) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        $rules = [
            'query' => self::optionalText($value['query'] ?? null, 191),
            'favorite' => self::enumValue($value['favorite'] ?? 'any', ['any', 'yes', 'no']),
            'rating_status' => self::enumValue($value['rating_status'] ?? 'all', ['all', 'rated', 'unrated']),
            'play_scope' => self::enumValue($value['play_scope'] ?? 'total', ['own', 'total', 'others', 'unplayed']),
            'date_scope' => self::enumValue($value['date_scope'] ?? 'any', ['any', 'own', 'total', 'others']),
            'played_from' => self::optionalDate($value['played_from'] ?? null),
            'played_to' => self::optionalDate($value['played_to'] ?? null),
            'rating_scope' => self::enumValue($value['rating_scope'] ?? 'community', ['own', 'community', 'both']),
            'min_plays' => self::boundedNumber($value['min_plays'] ?? 0, 0, 1000000000, true),
            'max_plays' => self::boundedNumber($value['max_plays'] ?? 0, 0, 1000000000, true),
            'min_user_rating' => self::boundedNumber($value['min_user_rating'] ?? 0, 0, 5, false),
            'max_user_rating' => self::boundedNumber($value['max_user_rating'] ?? 0, 0, 5, false),
            'min_rating' => self::boundedNumber($value['min_rating'] ?? 0, 0, 5, false),
            'max_rating' => self::boundedNumber($value['max_rating'] ?? 0, 0, 5, false),
            'min_rating_count' => self::boundedNumber($value['min_rating_count'] ?? 0, 0, 1000000000, true),
            'max_rating_count' => self::boundedNumber($value['max_rating_count'] ?? 0, 0, 1000000000, true),
            // 0 means "no bound" here, exactly as it does for plays and ratings,
            // so a list can ask for "before 1980" without inventing a floor.
            'min_year' => self::boundedNumber($value['min_year'] ?? 0, 0, 2049, true),
            'max_year' => self::boundedNumber($value['max_year'] ?? 0, 0, 2049, true),
            'genres' => self::genreIdList($value['genres'] ?? null),
        ];
        if (($rules['max_plays'] > 0 && $rules['min_plays'] > $rules['max_plays'])
            || ($rules['max_user_rating'] > 0 && $rules['min_user_rating'] > $rules['max_user_rating'])
            || ($rules['max_rating'] > 0 && $rules['min_rating'] > $rules['max_rating'])
            || ($rules['max_rating_count'] > 0 && $rules['min_rating_count'] > $rules['max_rating_count'])
            || ($rules['max_year'] > 0 && $rules['min_year'] > $rules['max_year'])
            || ($rules['played_from'] !== null && $rules['played_to'] !== null
                && $rules['played_from'] > $rules['played_to'])) {
            throw new BridgeRequestException('Minimalna wartość nie może przekraczać maksymalnej.');
        }
        return $rules;
    }

    /**
     * Genre identifiers a rule selects, cleaned to a short list of positive ints.
     *
     * The dictionary is closed (migration 029 seeds it), so an id that is not in
     * it simply collects nothing — there is no need to reject it and no way for
     * one to reach the SQL as anything but an integer.
     *
     * @return list<int>
     */
    private static function genreIdList(mixed $value): array
    {
        if (!is_array($value)) {
            return [];
        }
        $ids = [];
        foreach ($value as $entry) {
            $id = (int) (is_scalar($entry) ? $entry : 0);
            if ($id > 0 && !in_array($id, $ids, true)) {
                $ids[] = $id;
            }
            if (count($ids) >= 30) {
                break;
            }
        }
        return $ids;
    }

    /** @param array<string, mixed> $rules
     * @return array{0:string,1:array<string, int|float|string>}
     */
    private static function collectionRuleSql(array $rules): array
    {
        $conditions = [];
        $params = [];
        $query = is_string($rules['query'] ?? null) ? trim($rules['query']) : '';
        if ($query !== '') {
            [$conditions[], $params] = LibraryBrowser::searchRule($query);
        }
        // "Mine" in a rule is its author's: `rur` and `rps` are the author's ratings
        // and plays, whoever reads the list, and `opa` and `ups` are other people's.
        // A condition that can only hold for an existing row names the bare
        // column (`rur.favorite = 1`, not COALESCE(…) = 1): MySQL then knows the
        // LEFT JOIN is an inner one and may start from the few hundred rows of
        // this account's ratings instead of walking the whole library.
        if (($rules['favorite'] ?? 'any') === 'yes') {
            $conditions[] = 'rur.favorite = 1';
        } elseif (($rules['favorite'] ?? 'any') === 'no') {
            $conditions[] = 'COALESCE(rur.favorite, 0) = 0';
        }
        if (($rules['rating_status'] ?? 'all') === 'rated') {
            $conditions[] = 'rur.rating IS NOT NULL';
        } elseif (($rules['rating_status'] ?? 'all') === 'unrated') {
            $conditions[] = 'rur.rating IS NULL';
        }
        $playScope = $rules['play_scope'] ?? 'total';
        $playColumn = match ($playScope) {
            'own', 'unplayed' => 'COALESCE(rps.play_count, 0)',
            'others' => 'GREATEST(COALESCE(mpt.play_count, 0) - COALESCE(rps.play_count, 0) - COALESCE(ups.play_count, 0), 0)',
            default => 'COALESCE(mpt.play_count, 0)',
        };
        if ($playScope === 'unplayed') {
            $conditions[] = 'COALESCE(rps.play_count, 0) = 0';
        }
        // A range that excludes nothing ("from 0, no upper limit") is not written
        // at all. Every list used to carry three of them, each naming a joined
        // table, so every reading of every smart list joined everybody's ratings
        // and plays whether its rule mentioned them or not (collectionItemFrom).
        // And only the bounds of a condition that is written may be bound: the
        // driver rejects a parameter the statement never mentions.
        $minPlays = (int) ($rules['min_plays'] ?? 0);
        $maxPlays = self::unboundedMaximum($rules['max_plays'] ?? 0, 1000000000);
        if ($minPlays > 0 || $maxPlays < 1000000000) {
            $barePlays = match ($playScope) {
                'own', 'unplayed' => 'rps.play_count',
                'others' => null,
                default => 'mpt.play_count',
            };
            $conditions[] = ($minPlays > 0 && $barePlays !== null ? $barePlays : $playColumn)
                . ' BETWEEN :rule_min_plays AND :rule_max_plays';
            $params['rule_min_plays'] = $minPlays;
            $params['rule_max_plays'] = $maxPlays;
        }
        $ratingScope = $rules['rating_scope'] ?? 'community';
        if (in_array($ratingScope, ['own', 'both'], true)) {
            $minOwn = (float) ($rules['min_user_rating'] ?? 0);
            $maxOwn = self::unboundedMaximum($rules['max_user_rating'] ?? 0, 5);
            if ($minOwn > 0 || $maxOwn < 5) {
                $conditions[] = ($minOwn > 0 ? 'rur.rating' : 'COALESCE(rur.rating, 0)')
                    . ' BETWEEN :rule_min_user_rating AND :rule_max_user_rating';
                $params['rule_min_user_rating'] = $minOwn;
                $params['rule_max_user_rating'] = $maxOwn;
            }
        }
        if (in_array($ratingScope, ['community', 'both'], true)) {
            $minAverage = (float) ($rules['min_rating'] ?? 0);
            $maxAverage = self::unboundedMaximum($rules['max_rating'] ?? 0, 5);
            if ($minAverage > 0 || $maxAverage < 5) {
                $conditions[] = ($minAverage > 0 ? 'ra.avg_rating' : 'COALESCE(ra.avg_rating, 0)')
                    . ' BETWEEN :rule_min_rating AND :rule_max_rating';
                $params['rule_min_rating'] = $minAverage;
                $params['rule_max_rating'] = $maxAverage;
            }
        }
        $minRatingCount = (int) ($rules['min_rating_count'] ?? 0);
        $maxRatingCount = self::unboundedMaximum($rules['max_rating_count'] ?? 0, 1000000000);
        if ($minRatingCount > 0 || $maxRatingCount < 1000000000) {
            $conditions[] = ($minRatingCount > 0 ? 'ra.rating_count' : 'COALESCE(ra.rating_count, 0)')
                . ' BETWEEN :rule_min_rating_count AND :rule_max_rating_count';
            $params['rule_min_rating_count'] = $minRatingCount;
            $params['rule_max_rating_count'] = $maxRatingCount;
        }
        $dateScope = $rules['date_scope'] ?? 'any';
        $dateColumn = match ($dateScope) {
            'own' => 'rps.last_played_at',
            'total' => 'mpt.last_played_at',
            'others' => 'opa.last_played_at',
            default => null,
        };
        if ($dateColumn !== null && is_string($rules['played_from'] ?? null)) {
            $conditions[] = "{$dateColumn} >= :rule_played_from";
            $params['rule_played_from'] = $rules['played_from'] . ' 00:00:00';
        }
        if ($dateColumn !== null && is_string($rules['played_to'] ?? null)) {
            $conditions[] = "{$dateColumn} < DATE_ADD(:rule_played_to, INTERVAL 1 DAY)";
            $params['rule_played_to'] = $rules['played_to'] . ' 00:00:00';
        }
        // A release year and a genre are known for films, and only for those a
        // lookup has reached; a file with neither must drop out of a list that
        // asks for them rather than sneak in on a COALESCE to zero, which is why
        // these read the column directly instead of defaulting it.
        $minYear = (int) ($rules['min_year'] ?? 0);
        $maxYear = (int) ($rules['max_year'] ?? 0);
        if ($minYear > 0) {
            $conditions[] = 'mi.release_year >= :rule_min_year';
            $params['rule_min_year'] = $minYear;
        }
        if ($maxYear > 0) {
            $conditions[] = 'mi.release_year <= :rule_max_year';
            $params['rule_max_year'] = $maxYear;
        }
        $genres = is_array($rules['genres'] ?? null) ? $rules['genres'] : [];
        if ($genres !== []) {
            // Any of them, not all: "sci-fi or fantasy" is what a person means
            // by ticking two boxes, and "sci-fi and fantasy" collects almost
            // nothing on a real library.
            $placeholders = [];
            foreach (array_values($genres) as $index => $genreId) {
                $name = 'rule_genre_' . $index;
                $placeholders[] = ':' . $name;
                $params[$name] = (int) $genreId;
            }
            $conditions[] = 'EXISTS (SELECT 1 FROM media_item_genres mig'
                . ' WHERE mig.media_item_id = mi.id AND mig.genre_id IN (' . implode(', ', $placeholders) . '))';
        }
        return [$conditions === [] ? '' : ' AND ' . implode(' AND ', $conditions), $params];
    }

    /**
     * @param bool $withOwner Also project the playlist owner's own rating and
     *   favourite mark, for a list that chose to show them. Requires the caller
     *   to bind :owner_rating_user_id.
     */
    private static function collectionItemSelect(string $extraJoin, bool $withOwner, string $filterAndOrder): string
    {
        // The same columns every other listing selects (LibraryBrowser::ITEM_COLUMNS).
        $projection = 'SELECT ' . LibraryBrowser::ITEM_COLUMNS
                . ($withOwner ? ', uro.rating AS owner_rating, COALESCE(uro.favorite, 0) AS owner_favorite' : '');
        return $projection . self::collectionItemFrom($extraJoin, $withOwner, $projection . $filterAndOrder);
    }

    /**
     * The FROM/JOIN half of a collection item query.
     *
     * Split out so a query that only needs identifiers (cover candidates, the ZIP
     * list) can reuse the joins the rule filter refers to without carrying the
     * full projection.
     *
     * Only the tables the statement mentions are joined: `$referencedBy` is the
     * rest of its text (what it selects, filters and orders by), and a LEFT JOIN
     * on a key no part of it names changes nothing but the cost. That matters
     * for two of them — `ra` groups everybody's ratings and `opa` everybody
     * else's plays, once per statement — and every count and every cover of
     * every smart list used to pay for both (58 + 154 ms for one list of
     * favourites, per listing).
     */
    private static function collectionItemFrom(string $extraJoin, bool $withOwner, string $referencedBy): string
    {
        $uses = static fn (string $alias): bool => preg_match('/\b' . $alias . '\./', $referencedBy) === 1;
        // A second pass over user_ratings, for the playlist's owner rather than
        // for whoever is reading. Separate from `ur` on purpose: the reader's
        // own stars stay available, so rating a track from a list that shows the
        // author's opinion still works and still edits the right row.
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
                  FROM playback_stats WHERE user_id <> :author_other_user_id AND user_id NOT IN (' . self::UNCOUNTED_LISTENERS_SQL . ')
                  GROUP BY media_item_id
                ) opa ON opa.media_item_id = mi.id' : '')
            . ($uses('ups') ? '
                LEFT JOIN (
                  SELECT media_item_id, SUM(play_count) AS play_count
                  FROM playback_stats WHERE user_id <> :author_uncounted_user_id AND user_id IN (' . self::UNCOUNTED_LISTENERS_SQL . ')
                  GROUP BY media_item_id
                ) ups ON ups.media_item_id = mi.id' : '')
            . ($uses('ra') ? '
                LEFT JOIN (
                  SELECT media_item_id, AVG(rating) AS avg_rating, COUNT(rating) AS rating_count,
                         SUM(favorite) AS favorite_count
                  FROM user_ratings GROUP BY media_item_id
                ) ra ON ra.media_item_id = mi.id' : '')
            . $owner;
    }

    /**
     * Which items make up one playlist, as SQL every reading of it shares.
     *
     * Returns the extra join a hand-made list needs, the WHERE clause and its
     * parameters. The library is read by source (see librarySql): a music list
     * holds the music side's audio, so an audio file filed under the film
     * library never reaches a music list — or the account reading it.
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
            [$ruleWhere, $params] = self::collectionRuleSql($rules);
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
        $where = ' WHERE ' . self::librarySql((string) $collection['media_kind']) . "
                     AND mi.deleted_at IS NULL
                     AND mi.catalog_status = 'ready'" . $ruleWhere;
        return [$join, $where, $params];
    }

    /**
     * The rules of a smart list as stored, or null for a hand-made one.
     *
     * @param array<string, mixed> $collection
     * @return array<string, mixed>|null
     */
    private static function storedRules(array $collection): ?array
    {
        if (($collection['rules_json'] ?? null) === null) {
            return null;
        }
        $rules = json_decode((string) $collection['rules_json'], true, 32, JSON_THROW_ON_ERROR);
        return is_array($rules) ? $rules : null;
    }

    /** @param array<string, int|float|string> $params */
    private static function bindParams(PDOStatement $statement, array $params): void
    {
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
    }

    /** Binds the reader wherever the statement names them (see collectionItemFrom: joins come and go). */
    private static function bindIdentity(PDOStatement $statement, LegacyIdentity $identity): void
    {
        foreach ([':rating_user_id', ':playback_user_id'] as $placeholder) {
            if (str_contains($statement->queryString, $placeholder)) {
                $statement->bindValue($placeholder, $identity->userId, PDO::PARAM_INT);
            }
        }
    }

    /** @param array<string, mixed> $row
     * @return array<string, mixed>
     */
    private static function publicCollectionItem(array $row): array
    {
        // Present only when the playlist asked for its author's opinion; absent
        // rather than null, so "the owner has not rated this" and "nobody asked
        // for the owner's rating" stay distinguishable on the client.
        $owner = array_key_exists('owner_rating', $row)
            ? [
                'owner_rating' => $row['owner_rating'] === null ? null : (float) $row['owner_rating'],
                'owner_favorite' => (int) ($row['owner_favorite'] ?? 0) === 1,
            ]
            : [];
        // The item itself is the one every listing draws; a playlist adds only
        // its author's opinion. (This used to be a second copy of the whole
        // projection, and its film details had fallen behind the library's.)
        return LibraryBrowser::publicItem($row) + $owner;
    }

    private static function optionalString(mixed $value): ?string
    {
        return is_string($value) && trim($value) !== '' ? trim($value) : null;
    }

    /** @param array<int, string> $allowed */
    private static function enumValue(mixed $value, array $allowed): string
    {
        if (!is_string($value) || !in_array($value, $allowed, true)) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        return $value;
    }

    private static function boundedNumber(mixed $value, float $minimum, float $maximum, bool $integer): int|float
    {
        if (!is_int($value) && !is_float($value)) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        $number = (float) $value;
        if (!is_finite($number) || $number < $minimum || $number > $maximum || ($integer && floor($number) !== $number)) {
            throw new BridgeRequestException('Wartość reguły jest poza zakresem.');
        }
        return $integer ? (int) $number : $number;
    }

    private static function optionalDate(mixed $value): ?string
    {
        if ($value === null || $value === '') {
            return null;
        }
        if (!is_string($value) || preg_match('/\A(\d{4})-(\d{2})-(\d{2})\z/D', $value, $parts) !== 1
            || !checkdate((int) $parts[2], (int) $parts[3], (int) $parts[1])) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        return $value;
    }

    private static function unboundedMaximum(mixed $value, int|float $fallback): int|float
    {
        $number = is_int($value) || is_float($value) ? $value : 0;
        return $number == 0 ? $fallback : $number;
    }


    private function ratingSummary(int $userId, int $itemId): array
    {
        $statement = $this->database->prepare(
            'SELECT AVG(rating) AS avg_rating, COUNT(rating) AS rating_count, SUM(favorite) AS favorite_count,
                    MAX(CASE WHEN user_id = :user_id THEN rating END) AS user_rating,
                    MAX(CASE WHEN user_id = :favorite_user THEN favorite ELSE 0 END) AS user_favorite
             FROM user_ratings WHERE media_item_id = :item_id'
        );
        $statement->execute(['user_id' => $userId, 'favorite_user' => $userId, 'item_id' => $itemId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC) ?: [];
        return [
            'user_rating' => $row['user_rating'] === null ? null : (float) $row['user_rating'],
            'user_favorite' => (int) ($row['user_favorite'] ?? 0) === 1,
            'avg_rating' => round((float) ($row['avg_rating'] ?? 0), 1),
            'rating_count' => (int) ($row['rating_count'] ?? 0),
            'favorite_count' => (int) ($row['favorite_count'] ?? 0),
        ];
    }

    /**
     * How one playlist stands after a vote.
     *
     * Shaped like ratingSummary so the card can swap one for the other: the
     * viewer's own stars, the average and how many people cast one.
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
     * A listing draws dozens of cards and each needs three numbers; asking per
     * card would be dozens of round trips for one grouped read.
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

    /**
     * An item the caller may act on: it exists, it is of the expected kind, and
     * it sits in a library the caller's group can reach.
     *
     * The last part is the one that used to be missing. An identifier is only a
     * number, and a number typed into a request crosses libraries as easily as
     * it crosses folders: a music-only account rated films, read their titles
     * back through the queue listing and, with `can_edit_metadata`, retagged
     * them. The library is read from the item's root — where the file comes
     * from — with the same rule the transfer gateway applies, so "may play it"
     * and "may rate it" can never disagree.
     *
     * `$library` narrows further for callers that file the item under one
     * library, a playlist being the case: a music list takes music from the
     * music side, not any audio file from anywhere.
     *
     * @param string|list<string>|null $kind One kind, several, or any.
     */
    private function assertItem(
        LegacyIdentity $identity,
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

    private const MOST_AT_ONCE = 1000;

    /**
     * The files a request names, one (`media_item_id`) or many (`media_item_ids`), each once and in its order.
     *
     * @param array<string, mixed> $payload
     * @return non-empty-list<int>
     */
    private static function itemIds(array $payload): array
    {
        $ids = $payload['media_item_ids'] ?? [$payload['media_item_id'] ?? null];
        if (!is_array($ids) || $ids === [] || count($ids) > self::MOST_AT_ONCE) {
            throw new BridgeRequestException();
        }
        return array_values(array_unique(array_map(self::positiveId(...), $ids)));
    }

    /**
     * Those of the files that are there and open to whoever asks. One alone is refused with its reason; of many, the
     * ones that went away since the page was drawn are left out.
     *
     * @param non-empty-list<int> $ids
     * @return non-empty-list<int>
     */
    private function reachableItems(LegacyIdentity $identity, array $ids, string|array $kind, ?string $library = null): array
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
     * Whether an item exists and sits in a library the caller can reach; for
     * callers that drop an unreachable item quietly instead of refusing.
     */
    private function itemAccessible(LegacyIdentity $identity, int $itemId): bool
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
     * Root kinds (`media_roots.media_kind`) whose files the caller may reach.
     *
     * The transfer gateway's rule, restated for queries: a music root needs the
     * music right, a film root the film right, and a mixed root either.
     *
     * @return list<string>
     */
    private function accessibleRootKinds(LegacyIdentity $identity): array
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

    private function rootAccessible(LegacyIdentity $identity, string $rootKind): bool
    {
        return in_array($rootKind, $this->accessibleRootKinds($identity), true);
    }

    /**
     * `mr.media_kind IN (...)` for the roots the caller may reach, or a condition
     * that matches nothing. Safe to inline: the values come from the fixed set in
     * accessibleRootKinds, never from a request.
     */
    private function accessibleRootSql(LegacyIdentity $identity, string $rootAlias = 'mr'): string
    {
        $kinds = $this->accessibleRootKinds($identity);
        return $kinds === []
            ? '1 = 0'
            : "{$rootAlias}.media_kind IN ('" . implode("', '", $kinds) . "')";
    }

    /**
     * The files that make up one library, read by where they come from.
     *
     * A library is a source, not a file type. Lists used to pick "music" as
     * "every audio file", which on an installation whose film roots carry a
     * soundtrack or two put those into the music lists of an account that has
     * no film library at all. The file type stays as a second condition — a
     * music list plays audio — and a mixed root counts for both, split by what
     * the file is.
     */
    private static function librarySql(string $library, string $itemAlias = 'mi', string $rootAlias = 'mr'): string
    {
        return $library === 'movies'
            ? "({$rootAlias}.media_kind IN ('movies', 'mixed') AND {$itemAlias}.media_kind = 'video')"
            : "({$rootAlias}.media_kind IN ('music', 'mixed') AND {$itemAlias}.media_kind = 'audio')";
    }

    /** @param array<string, mixed>|null $details */
    private function audit(?int $actor, string $action, string $targetType, ?string $targetId, ?array $details): void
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
        // Occasional pruning keeps the trail from growing for ever without a
        // scheduled job — the same trick download_events uses. One entry in two
        // hundred pays for it, and only rows past the retention window go.
        if (random_int(1, 200) === 1) {
            $this->database->prepare(
                'DELETE FROM audit_log WHERE created_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :days DAY)'
            )->execute(['days' => self::AUDIT_RETENTION_DAYS]);
        }
    }

    private function assertPermission(LegacyIdentity $identity, string $permission): void
    {
        if ($identity->isOperator()) {
            return;
        }
        if (!in_array($permission, PermissionGroups::FLAGS, true)) {
            throw new BridgeAuthorizationException('Nieprawidłowe uprawnienie.');
        }
        // Resolve rights from the account's permission group — the same source
        // the session and the download gateway use — so an operator-defined
        // group actually governs these actions instead of only hiding buttons.
        if (($this->effectivePermissionsFor($identity)[$permission] ?? false) !== true) {
            throw new BridgeAuthorizationException('Ta operacja jest wyłączona dla Twojej grupy.');
        }
    }

    /** @return array<string, bool|int|string> */
    private function effectivePermissionsFor(LegacyIdentity $identity): array
    {
        return $this->effectivePermissions[$identity->userId]
            ??= (new PermissionGroups($this->database))->effective($identity->userId);
    }

    /** @return array{music:bool,movies:bool} */
    private function libraryAccess(LegacyIdentity $identity): array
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

    /**
     * Public so an import can refuse an upload it would never be allowed to apply.
     *
     * Finding out at the end — after a file has been read, matched and reviewed —
     * that the account may not create a playlist is a waste of somebody's
     * afternoon, so the same right is checked at the start too.
     */
    public function assertCanCreateCollections(LegacyIdentity $identity): void
    {
        $this->assertPermission($identity, 'can_create_collections');
    }

    /**
     * Public for the same reason: handing out a guest link is sharing, and the
     * rule for who may share already lives here rather than in the router.
     */
    public function assertCanShare(LegacyIdentity $identity): void
    {
        $this->assertPermission($identity, 'can_share');
    }

    /**
     * Public for the ratings import: a file of ratings answers to the same rights
     * as rating by hand. It did not — a group without `can_rate`, the guest group
     * for one, could import votes straight into the averages that "best rated"
     * and smart playlists are built on.
     */
    public function assertCanRate(LegacyIdentity $identity): void
    {
        $this->assertPermission($identity, 'can_rate');
    }

    public function assertCanFavorite(LegacyIdentity $identity): void
    {
        $this->assertPermission($identity, 'can_favorite');
    }

    /** Refuse a library (music/movies) the caller's group does not cover. */
    public function assertLibraryAccess(LegacyIdentity $identity, string $kind): void
    {
        $access = $this->libraryAccess($identity);
        if (($kind === 'music' && !$access['music']) || ($kind === 'movies' && !$access['movies'])) {
            throw new BridgeAuthorizationException('Ta biblioteka jest niedostępna dla Twojej grupy.');
        }
    }

    /**
     * Restrict an optional kind filter to the libraries the caller may see:
     * a requested kind must be accessible, "both" narrows to the accessible one,
     * and '' means nothing at all is accessible.
     */
    private function narrowLibraryKind(LegacyIdentity $identity, ?string $kind): ?string
    {
        $access = $this->libraryAccess($identity);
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

    private static function assertAdmin(LegacyIdentity $identity): void
    {
        if (!$identity->isOperator()) {
            throw new BridgeAuthorizationException('Wymagane są uprawnienia administratora.');
        }
    }

    /**
     * When something reported now took place, in SQL: `age_ms` ago, for a report that waited in the browser for a
     * network. How long ago, and not when: the browser's own clock may be wrong.
     *
     * @param array<string, mixed> $payload
     */
    private static function happened(array $payload): string
    {
        $age = $payload['age_ms'] ?? 0;
        if (!is_int($age) || $age < 0) {
            throw new BridgeRequestException();
        }
        return 'DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL ' . min($age, 30 * 86_400_000) * 1000 . ' MICROSECOND)';
    }

    private static function positiveId(mixed $value): int
    {
        if (is_int($value) && $value > 0) {
            return $value;
        }
        throw new BridgeRequestException();
    }

    /** @param int $maximum in characters, as the form and the column count them */
    private static function optionalText(mixed $value, int $maximum): ?string
    {
        if ($value === null || $value === '') {
            return null;
        }
        if (!is_string($value) || preg_match('//u', $value) !== 1) {
            throw new BridgeRequestException();
        }
        $value = trim($value);
        if (preg_match('/[\x00-\x1F\x7F]/u', $value) === 1) {
            throw new BridgeRequestException('Tekst zawiera niedozwolone znaki, na przykład nową linię.');
        }
        if (mb_strlen($value, 'UTF-8') > $maximum) {
            throw new BridgeRequestException('Tekst jest za długi.');
        }
        return $value === '' ? null : $value;
    }

    /** Text kept for display that nobody can be asked to shorten: cut to size instead of refused. */
    private static function clippedText(mixed $value, int $maximum): string
    {
        if (!is_string($value) || preg_match('//u', $value) !== 1) {
            return '';
        }
        return mb_substr(trim((string) preg_replace('/[\x00-\x1F\x7F]+/u', ' ', $value)), 0, $maximum, 'UTF-8');
    }

    /** Same rules as self-registration, so an operator cannot mint a name the sign-in form would reject. */
    private static function username(mixed $value): string
    {
        $username = self::optionalText($value, 191);
        if ($username === null || preg_match(AccountGateway::USERNAME_PATTERN, $username) !== 1) {
            throw new BridgeRequestException(AccountGateway::USERNAME_RULE);
        }
        return $username;
    }

    /** The same rule as sign-up and the account page (AccountGateway::assertPassword). */
    private static function password(mixed $value): string
    {
        if (!is_string($value)) {
            throw new BridgeRequestException('Hasło musi mieć co najmniej 12 znaków.');
        }
        AccountGateway::assertPassword($value);
        return $value;
    }

    private static function role(mixed $value): string
    {
        if (!is_string($value) || !in_array($value, ['user', 'admin', 'super_admin'], true)) {
            throw new BridgeRequestException();
        }
        return $value;
    }
}
