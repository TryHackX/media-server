<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** "Do not suggest": what an account waved away on its start page. */
final class HomeDismissals
{
    /** Nobody declines this many suggestions by hand; past it, "reset" is the answer. */
    private const MAX_DISMISSALS = 2000;

    /** @var array<string, array<int, true>> what the account declined, by kind (read once) */
    private array $dismissed = [];

    /** @param array{music:bool,movies:bool} $access libraries the caller may open (Access::accessibleLibraries) */
    public function __construct(private readonly PDO $database, private readonly Identity $identity, private readonly array $access)
    {
    }

    /**
     * "Nie proponuj" — and its undo, and forgetting all of them.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function dismiss(array $payload): array
    {
        if ($this->identity->isGuest) {
            // A guest account is one login shared by many: what one visitor
            // declines must not disappear for the next.
            throw new BridgeAuthorizationException('Konto gościa nie zapisuje ukrytych propozycji.');
        }
        if (($payload['reset'] ?? false) === true) {
            $this->database->prepare('DELETE FROM home_dismissals WHERE user_id = :user_id')
                ->execute(['user_id' => $this->identity->userId]);
            return ['success' => true, 'dismissed_count' => 0];
        }
        $key = $payload['key'] ?? null;
        $hidden = $payload['hidden'] ?? true;
        if (!is_string($key) || !is_bool($hidden)
            || preg_match('/\A(item|folder):([1-9][0-9]{0,17})\z/D', $key, $parts) !== 1) {
            throw new BridgeRequestException();
        }
        $kind = $parts[1];
        $id = (int) $parts[2];
        // Only something the account could have been shown: otherwise this would be a way to ask "does file 123
        // exist?"
        if (!$this->reachable($kind, $id)) {
            throw new BridgeRequestException();
        }
        if ($hidden) {
            if ($this->dismissedCount() >= self::MAX_DISMISSALS) {
                throw new BridgeRequestException('Lista ukrytych propozycji jest pełna. Przywróć ukryte propozycje i spróbuj ponownie.');
            }
            $this->database->prepare(
                'INSERT IGNORE INTO home_dismissals (user_id, subject_kind, subject_id)
                 VALUES (:user_id, :kind, :id)'
            )->execute(['user_id' => $this->identity->userId, 'kind' => $kind, 'id' => $id]);
        } else {
            $this->database->prepare(
                'DELETE FROM home_dismissals WHERE user_id = :user_id AND subject_kind = :kind AND subject_id = :id'
            )->execute(['user_id' => $this->identity->userId, 'kind' => $kind, 'id' => $id]);
        }
        $this->dismissed = [];
        return ['success' => true, 'hidden' => $hidden, 'dismissed_count' => $this->dismissedCount()];
    }

    /** Whether a file or a folder is one this account's libraries hold. */
    private function reachable(string $kind, int $id): bool
    {
        if ($kind === 'item') {
            $statement = $this->database->prepare(
                "SELECT mr.media_kind AS root_kind, mi.media_kind
                   FROM media_items mi
                   INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                  WHERE mi.id = :id AND mi.deleted_at IS NULL
                  LIMIT 1"
            );
            $statement->execute(['id' => $id]);
            $row = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($row)) {
                return false;
            }
            // The same reading as LibraryRules::filesSql().
            return match ($row['media_kind']) {
                'audio' => $this->access['music'] && in_array($row['root_kind'], ['music', 'mixed'], true),
                'video' => $this->access['movies'] && in_array($row['root_kind'], ['movies', 'mixed'], true),
                default => false,
            };
        }
        $statement = $this->database->prepare(
            'SELECT mr.media_kind
               FROM media_directories md
               INNER JOIN media_roots mr ON mr.id = md.root_id AND mr.is_enabled = 1
              WHERE md.id = :id AND md.deleted_at IS NULL
              LIMIT 1'
        );
        $statement->execute(['id' => $id]);
        return match ($statement->fetchColumn()) {
            'music' => $this->access['music'],
            'movies' => $this->access['movies'],
            'mixed' => $this->access['music'] || $this->access['movies'],
            default => false,
        };
    }

    /** @return array<int, true> ids the account declined, of one kind */
    public function dismissedIds(string $kind): array
    {
        if (!isset($this->dismissed[$kind])) {
            $statement = $this->database->prepare(
                'SELECT subject_id FROM home_dismissals WHERE user_id = :user_id AND subject_kind = :kind'
            );
            $statement->execute(['user_id' => $this->identity->userId, 'kind' => $kind]);
            $this->dismissed[$kind] = array_fill_keys(array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN)), true);
        }
        return $this->dismissed[$kind];
    }

    public function dismissedCount(): int
    {
        return count($this->dismissedIds('item')) + count($this->dismissedIds('folder'));
    }

    /**
     * The series the account declined: those an episode of which it dismissed.
     *
     * @return array<int, true> lookup ids
     */
    public function declinedSeries(): array
    {
        if ($this->dismissedIds('item') === []) {
            return [];
        }
        $statement = $this->database->prepare(
            "SELECT DISTINCT tl.id
               FROM home_dismissals hd
               INNER JOIN media_items mi ON mi.id = hd.subject_id
               INNER JOIN media_title_lookups tl
                       ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash AND tl.is_episode = 1
              WHERE hd.user_id = :user_id AND hd.subject_kind = 'item'"
        );
        $statement->execute(['user_id' => $this->identity->userId]);
        return array_fill_keys(array_map('intval', $statement->fetchAll(PDO::FETCH_COLUMN)), true);
    }
}
