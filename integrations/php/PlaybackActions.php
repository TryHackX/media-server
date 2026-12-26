<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What an account thinks of a file and how far it got in it. */
final class PlaybackActions
{
    /** The accounts that asked to be left out of what others are shown about plays. */
    public const UNCOUNTED_LISTENERS_SQL = "SELECT id FROM users WHERE JSON_UNQUOTE(JSON_EXTRACT(preferences_json, '$.uncounted')) = 'true'";

    private readonly Access $access;
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
        $this->trail = new AuditLog($database);
    }

    /** Half a star to five, or null for "no opinion". */
    public static function ratingValue(mixed $value): ?float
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
    public function rate(Identity $identity, array $payload): array
    {
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $hasRating = array_key_exists('rating', $payload);
        $hasFavorite = array_key_exists('favorite', $payload);
        if ($hasRating) {
            $this->access->assertPermission($identity, 'can_rate');
        }
        if ($hasFavorite) {
            $this->access->assertPermission($identity, 'can_favorite');
        }
        if (!$hasRating && !$hasFavorite) {
            throw new BridgeRequestException('Brak oceny lub ulubionego.');
        }
        $rating = $hasRating ? self::ratingValue($payload['rating']) : null;
        $favorite = $hasFavorite ? $payload['favorite'] : null;
        if ($hasFavorite && !is_bool($favorite)) {
            throw new BridgeRequestException();
        }
        $this->access->assertItem($identity, $itemId);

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
            $this->trail->audit($identity->userId, 'media.rating', 'media_item', (string) $itemId, [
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
    public function playback(Identity $identity, array $payload): array
    {
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $event = $payload['event'] ?? null;
        $position = $payload['position_ms'] ?? 0;
        if (!is_string($event) || !in_array($event, ['start', 'progress', 'complete'], true)) {
            throw new BridgeRequestException();
        }
        if (!is_int($position) || $position < 0 || $position > 31_536_000_000) {
            throw new BridgeRequestException();
        }
        $this->access->assertItem($identity, $itemId);
        if ($identity->isGuest) {
            return ['success' => true];
        }

        $increment = $event === 'start' ? 1 : 0;
        $storedPosition = $event === 'complete' ? 0 : $position;
        $this->database->beginTransaction();
        try {
            // A 'start' counts a play and leaves the place alone: a zero with a play counted means "watched to the
            // end" everywhere else.
            // One that waited for the network counts all the same, but a place saved since, on another device, stays. The
            // time comes last: what stands before it still compares with the old one.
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
     * Take one title off the "continue" shelf without touching its history.
     *
     * @param array<string, mixed> $payload
     * @return array{success:true,hidden:bool}
     */
    public function dismissContinue(Identity $identity, array $payload): array
    {
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $hidden = $payload['hidden'] ?? true;
        if (!is_bool($hidden)) {
            throw new BridgeRequestException();
        }
        $this->access->assertItem($identity, $itemId);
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
     * Give many files a heart at once, or take it away.
     *
     * @param array<string, mixed> $payload
     * @return array{changed:list<int>}
     */
    public function setFavorites(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_favorite');
        $favorite = $payload['favorite'] ?? null;
        if (!is_bool($favorite)) {
            throw new BridgeRequestException();
        }
        $ids = $this->access->reachableItems($identity, Input::itemIds($payload), ['audio', 'video']);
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
                $this->trail->audit($identity->userId, 'media.favorites', 'media_item', null, ['items' => count($changed), 'favorite' => $favorite]);
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['changed' => $changed];
    }

    /**
     * @param array<string, mixed> $payload
     * @return array{success:true}
     */
    public function chooseTracks(Identity $identity, array $payload): array
    {
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $this->access->assertItem($identity, $itemId, 'video');
        (new TrackChoices($this->database))->save($identity, $itemId, $payload);
        return ['success' => true];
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
}
