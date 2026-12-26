<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** By how much an account moves the subtitles of a film. A track is known by its words, as in TrackChoices: its number changes when a file is put beside the film. */
final class SubtitleShifts
{
    private const MOST_MS = 600000;

    public function __construct(private readonly PDO $database)
    {
    }

    /** @return list<array<string, mixed>> the words of each moved track, and `shift_ms`: later above zero, earlier below */
    public function forItem(Identity $identity, int $mediaItemId): array
    {
        $statement = $this->database->prepare('SELECT track_json, shift_ms FROM user_subtitle_shifts WHERE user_id = :user_id AND media_item_id = :item_id');
        $statement->execute(['user_id' => $identity->userId, 'item_id' => $mediaItemId]);
        return array_map(
            static fn (array $row): array => json_decode((string) $row['track_json'], true, 8, JSON_THROW_ON_ERROR) + ['shift_ms' => (int) $row['shift_ms']],
            $statement->fetchAll(PDO::FETCH_ASSOC)
        );
    }

    /** @param array<string, mixed> $payload `track`: its words, and `shift_ms`; zero forgets it */
    public function save(Identity $identity, int $mediaItemId, array $payload): void
    {
        $words = TrackChoices::words($payload['track'] ?? null);
        $shift = $payload['shift_ms'] ?? null;
        if ($words === null || $words === TrackChoices::OFF || !is_int($shift) || abs($shift) > self::MOST_MS) {
            throw new BridgeRequestException();
        }
        if ($identity->isGuest) {
            return;
        }
        $track = ['user_id' => $identity->userId, 'item_id' => $mediaItemId, 'hash' => hash('sha256', $words, true)];
        if ($shift === 0) {
            $this->database->prepare('DELETE FROM user_subtitle_shifts WHERE user_id = :user_id AND media_item_id = :item_id AND track_hash = :hash')->execute($track);
            return;
        }
        $this->database->prepare(
            'INSERT INTO user_subtitle_shifts (user_id, media_item_id, track_hash, track_json, shift_ms) VALUES (:user_id, :item_id, :hash, :words, :shift)
             ON DUPLICATE KEY UPDATE shift_ms = VALUES(shift_ms)'
        )->execute($track + ['words' => $words, 'shift' => $shift]);
    }
}
