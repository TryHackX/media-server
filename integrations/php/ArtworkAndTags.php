<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Covers and words people give to files. They live in the catalogue; the files are not touched. */
final class ArtworkAndTags
{
    private readonly Access $access;
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->access = new Access($database);
        $this->trail = new AuditLog($database);
    }

    /**
     * The cover somebody uploaded for a track, if any.
     *
     * @return array{mime_type:string,image_data:string}|null
     */
    public function artwork(Identity $identity, int $itemId): ?array
    {
        $this->access->assertItem($identity, $itemId);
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
    public function saveArtwork(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_edit_metadata');
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        $this->access->assertItem($identity, $itemId, ['audio', 'video']);
        $dataUrl = $payload['data_url'] ?? null;
        if ($dataUrl === null) {
            $this->database->prepare(
                'DELETE FROM media_artwork_overrides WHERE media_item_id = :item_id'
            )->execute(['item_id' => $itemId]);
            $this->trail->audit($identity->userId, 'media.artwork_remove', 'media_item', (string) $itemId, null);
            return ['success' => true, 'removed' => true, 'artwork_revision' => null];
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
        $this->trail->audit($identity->userId, 'media.artwork_override', 'media_item', (string) $itemId, [
            'mime_type' => $mimeType, 'bytes' => strlen($image),
        ]);
        return ['success' => true, 'removed' => false, 'artwork_revision' => strtoupper(substr(hash('sha256', $image), 0, 16))];
    }

    /**
     * Validate an uploaded cover and return its type and bytes.
     *
     * @return array{0:string,1:string} mime type and raw image bytes
     */
    public static function decodeArtwork(mixed $dataUrl): array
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
        // What is stored — and later sent as Content-Type — is what the bytes are, not what the upload called them: a
        // PNG labelled image/jpeg would be served as a JPEG.
        $detected = is_string($info['mime'] ?? null) ? $info['mime'] : '';
        if (!in_array($detected, ['image/jpeg', 'image/png', 'image/webp'], true)) {
            throw new BridgeRequestException('Nieprawidłowa okładka.');
        }
        return [$detected, $image];
    }

    /** @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function saveMetadata(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_edit_metadata');
        $itemId = Input::positiveId($payload['media_item_id'] ?? null);
        // Films need this as much as tracks do — a rip is named by whoever ripped it, and the catalogue is the only
        // place a better name can live, because the file itself is never written to.
        $this->access->assertItem($identity, $itemId, ['audio', 'video']);
        if (($payload['restore'] ?? false) === true) {
            $this->database->prepare('DELETE FROM media_metadata_overrides WHERE media_item_id = :item_id')->execute(['item_id' => $itemId]);
            $this->trail->audit($identity->userId, 'media.metadata_restore', 'media_item', (string) $itemId, null);
            return ['success' => true, 'metadata' => $this->itemWords($identity, $itemId)];
        }
        // Only what the request names is written: a field that was not changed goes on following the file. Empty text
        // means "none", and null "what the file says"; an empty title cannot be, so it is the file's again.
        $values = [];
        foreach (['title' => 512, 'artist' => 512, 'album' => 512, 'year' => 16, 'genre' => 191] as $key => $max) {
            if (array_key_exists($key, $payload)) {
                $values[$key] = Input::optionalText($payload[$key], $max) ?? ($payload[$key] === null || $key === 'title' ? null : '');
            }
        }
        if ($values === []) {
            throw new BridgeRequestException('Brak zmian do zapisania.');
        }
        $names = array_keys($values);
        $this->database->prepare(
            'INSERT INTO media_metadata_overrides (media_item_id, updated_by, ' . implode(', ', $names) . ')
             VALUES (:item_id, :updated_by, :' . implode(', :', $names) . ')
             ON DUPLICATE KEY UPDATE updated_by = VALUES(updated_by), '
            . implode(', ', array_map(static fn (string $name): string => "{$name} = VALUES({$name})", $names))
        )->execute($values + ['item_id' => $itemId, 'updated_by' => $identity->userId]);
        $this->trail->audit($identity->userId, 'media.metadata_override', 'media_item', (string) $itemId, $values);
        return ['success' => true, 'metadata' => $this->itemWords($identity, $itemId)];
    }

    /**
     * Give many files one genre; the other corrections of their descriptions stay.
     *
     * @param array<string, mixed> $payload `changes`: genres (null for the file's own) and the files that get each
     * @return array{before:list<array{genre:string|null,media_item_ids:list<int>}>} the same the other way round, for taking it back
     */
    public function setGenres(Identity $identity, array $payload): array
    {
        $this->access->assertPermission($identity, 'can_edit_metadata');
        $changes = $payload['changes'] ?? null;
        if (!is_array($changes) || !array_is_list($changes) || $changes === [] || count($changes) > Input::MOST_AT_ONCE) {
            throw new BridgeRequestException();
        }
        $wanted = [];
        foreach ($changes as $change) {
            $genre = Input::optionalText(is_array($change) ? $change['genre'] ?? null : null, 191);
            foreach ($this->access->reachableItems($identity, Input::itemIds((array) $change), ['audio', 'video']) as $itemId) {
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
            $this->trail->audit($identity->userId, 'media.genre', 'media_item', null, ['items' => count($wanted), 'genre' => implode(', ', array_unique(array_map(strval(...), $wanted)))]);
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

    /** @return array<string, string|null> the words an item is shown with */
    private function itemWords(Identity $identity, int $itemId): array
    {
        $statement = $this->database->prepare(Collections::collectionItemSelect('', false, '') . ' WHERE mi.id = :item_id');
        Input::bindIdentity($statement, $identity);
        $statement->bindValue(':item_id', $itemId, PDO::PARAM_INT);
        $statement->execute();
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        return is_array($row) ? array_intersect_key(MediaItem::publicItem($row), array_flip(['title', 'artist', 'album', 'year', 'genre'])) : [];
    }
}
