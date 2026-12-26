<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/**
 * The sound and the subtitles an account chose in a folder of films, so the next episode starts with the same.
 *
 * Kept as what a person chose (a language, "Lektor", forced or not), never as a number: the same words stand
 * elsewhere in the next file, and shared/viewer/track-choice.ts finds them there.
 */
final class TrackChoices
{
    /** A folder of one season: what was chosen in another season of the series is good there too. */
    private const SEASON = '~\b(?:season|sezon|seria|series|staffel)\s*\d{1,3}\b|\bS\d{1,2}\b|^\d{1,2}$~iu';

    public const OFF = '{"off":true}';

    public function __construct(private readonly PDO $database)
    {
    }

    /** @return array{audio:array<string, mixed>|null,subtitles:array<string, mixed>|null} */
    public function forItem(Identity $identity, int $mediaItemId): array
    {
        $chosen = ['audio' => null, 'subtitles' => null];
        if ($identity->isGuest) {
            return $chosen;
        }
        $statement = $this->database->prepare(
            'SELECT tc.audio_json AS audio, tc.subtitles_json AS subtitles, there.name AS there, here.name AS here, there.id = here.id AS same
               FROM media_items mi
               INNER JOIN media_directories here ON here.root_id = mi.root_id AND here.path_hash = mi.directory_hash
               INNER JOIN user_track_choices tc ON tc.user_id = :user_id
               INNER JOIN media_directories there ON there.id = tc.directory_id AND there.root_id = here.root_id
                      AND (there.id = here.id OR there.parent_path_hash = here.parent_path_hash)
              WHERE mi.id = :item_id
              ORDER BY same DESC, tc.updated_at DESC'
        );
        $statement->execute(['user_id' => $identity->userId, 'item_id' => $mediaItemId]);
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            if ((int) $row['same'] !== 1 && (!self::isSeason((string) $row['here']) || !self::isSeason((string) $row['there']))) {
                continue;
            }
            foreach (array_keys($chosen) as $part) {
                $chosen[$part] ??= is_string($row[$part]) ? json_decode($row[$part], true) : null;
            }
        }
        return $chosen;
    }

    /** @param array<string, mixed> $payload `audio` or `subtitles` (or both): the track chosen, or `{"off": true}` */
    public function save(Identity $identity, int $mediaItemId, array $payload): void
    {
        $audio = self::words($payload['audio'] ?? null);
        $subtitles = self::words($payload['subtitles'] ?? null);
        if ($audio === null && $subtitles === null) {
            throw new BridgeRequestException();
        }
        if ($identity->isGuest) {
            return;
        }
        $this->database->prepare(
            'INSERT INTO user_track_choices (user_id, directory_id, audio_json, subtitles_json)
             SELECT :user_id, md.id, :audio, :subtitles
               FROM media_items mi
               INNER JOIN media_directories md ON md.root_id = mi.root_id AND md.path_hash = mi.directory_hash
              WHERE mi.id = :item_id
             ON DUPLICATE KEY UPDATE audio_json = COALESCE(VALUES(audio_json), audio_json),
                                     subtitles_json = COALESCE(VALUES(subtitles_json), subtitles_json),
                                     updated_at = CURRENT_TIMESTAMP(6)'
        )->execute(['user_id' => $identity->userId, 'audio' => $audio, 'subtitles' => $subtitles, 'item_id' => $mediaItemId]);
    }

    private static function isSeason(string $folder): bool
    {
        return preg_match(self::SEASON, $folder) === 1;
    }

    /** What is kept of a track, as JSON; null when none was named. */
    public static function words(mixed $track): ?string
    {
        if ($track === null) {
            return null;
        }
        if (!is_array($track)) {
            throw new BridgeRequestException();
        }
        if (($track['off'] ?? false) === true) {
            return self::OFF;
        }
        $language = $track['language'] ?? null;
        $title = $track['title'] ?? '';
        $layout = $track['layout'] ?? '';
        if (!is_string($language) || preg_match('/^[A-Za-z0-9-]{2,16}$/D', $language) !== 1
            || !is_string($title) || mb_strlen($title) > 96 || !is_string($layout) || mb_strlen($layout) > 32) {
            throw new BridgeRequestException();
        }
        return json_encode([
            'language' => strtolower($language), 'title' => $title, 'layout' => $layout,
            'forced' => ($track['forced'] ?? false) === true, 'image' => ($track['image'] ?? false) === true,
        ], JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE);
    }
}
