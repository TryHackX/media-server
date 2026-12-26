<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** How an account wants its interface. */
final class Preferences
{
    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * Interface preferences that belong to the person, not the installation.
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
            // Polish stays the default for accounts that never chose: reading the browser's language instead would
            // quietly switch the interface for everyone who has been using it in Polish all along.
            'language' => in_array($language, ['pl', 'en'], true) ? $language : 'pl',
            // The interface's colours: 'emerald' (the original) or 'blue' („Estoril Blue”).
            'theme' => in_array($theme, ['emerald', 'blue'], true) ? $theme : 'emerald',
            'queue' => [
                'index' => ($queue['index'] ?? true) === true,
                'favorite' => ($queue['favorite'] ?? true) === true,
                'rating' => in_array($rating, ['own', 'average', 'none'], true) ? $rating : 'own',
            ],
            'uncounted' => is_array($stored) && ($stored['uncounted'] ?? false) === true,
            'hide_rude_presets' => is_array($stored) && ($stored['hide_rude_presets'] ?? false) === true,
            'level_loudness' => !is_array($stored) || ($stored['level_loudness'] ?? true) === true,
            'music_reserve' => is_array($stored) && in_array($stored['music_reserve'] ?? null, [0, 1, 10], true) ? $stored['music_reserve'] : 3,
            'still_watching' => !is_array($stored) || ($stored['still_watching'] ?? true) === true,
            'tracks' => ['audio' => $spoken($tracks['audio'] ?? null), 'subtitles' => $spoken($tracks['subtitles'] ?? null)],
        ];
    }

    /** @return array<string, mixed> */
    public function preferences(Identity $identity): array
    {
        $statement = $this->database->prepare('SELECT preferences_json FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $identity->userId]);
        return self::normalizePreferences($statement->fetchColumn());
    }

    /**
     * Only what the request names is changed.
     *
     * @param array<string, mixed> $payload
     */
    public function savePreferences(Identity $identity, array $payload): array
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
}
