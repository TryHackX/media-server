<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOException;

/**
 * Signing in a television with a phone. The television shows a short code; somebody signed in reads what it belongs
 * to and lets it in; and the browser that asked, and no other, is signed in as them. The number of the request stays
 * in that browser's session, so whoever only sees the code cannot collect the answer.
 */
final class DeviceLogins
{
    public const LIFETIME_SECONDS = 300;
    /** Read from across a room and typed on a phone: nothing that looks like something else. */
    private const LETTERS = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
    private const LENGTH = 6;

    public function __construct(private readonly PDO $database, private readonly string $key)
    {
    }

    /** @return array{id:int,code:string} */
    public function ask(string $device, string $clientDigest): array
    {
        $this->database->exec('DELETE FROM device_logins WHERE expires_at < DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 DAY)');
        for ($try = 1; ; $try++) {
            $code = '';
            for ($letter = 0; $letter < self::LENGTH; $letter++) {
                $code .= self::LETTERS[random_int(0, strlen(self::LETTERS) - 1)];
            }
            try {
                $this->database->prepare(
                    'INSERT INTO device_logins (code_hash, device_label, client_digest, expires_at)
                     VALUES (:code, :device, :client, DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL ' . self::LIFETIME_SECONDS . ' SECOND))'
                )->execute(['code' => $this->digest($code), 'device' => mb_strcut($device, 0, 64), 'client' => $clientDigest]);
                return ['id' => (int) $this->database->lastInsertId(), 'code' => $code];
            } catch (PDOException $taken) {
                if ($taken->getCode() !== '23000' || $try === 5) {
                    throw $taken;
                }
            }
        }
    }

    /**
     * The device a code belongs to, and whether it asks from the same address: a code that somebody sent comes from
     * elsewhere.
     *
     * @return array{id:int,device:string,nearby:bool}
     */
    public function look(string $code, string $clientDigest): array
    {
        $statement = $this->database->prepare(
            'SELECT id, device_label, client_digest FROM device_logins
             WHERE code_hash = :code AND user_id IS NULL AND expires_at > CURRENT_TIMESTAMP(6)'
        );
        $statement->execute(['code' => $this->digest(strtoupper(preg_replace('/[^A-Za-z0-9]/', '', $code) ?? ''))]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Ten kod jest nieprawidłowy albo minął jego czas. Sprawdź kod na telewizorze.');
        }
        return ['id' => (int) $row['id'], 'device' => (string) $row['device_label'], 'nearby' => hash_equals((string) $row['client_digest'], $clientDigest)];
    }

    /** The answer from the phone; null turns the device away, and it is told so. */
    public function answer(int $id, ?int $userId): void
    {
        $statement = $this->database->prepare($userId === null
            ? 'DELETE FROM device_logins WHERE id = :id AND user_id IS NULL'
            : 'UPDATE device_logins SET user_id = :user_id WHERE id = :id AND user_id IS NULL AND expires_at > CURRENT_TIMESTAMP(6)');
        $statement->execute(['id' => $id] + ($userId === null ? [] : ['user_id' => $userId]));
        if ($statement->rowCount() !== 1) {
            throw new CatalogItemNotFoundException('Ten kod jest nieprawidłowy albo minął jego czas. Sprawdź kod na telewizorze.');
        }
    }

    /** What the device that asked is told: the account it is let in as, once, or "waiting", "expired" or "refused". */
    public function collect(int $id): int|string
    {
        // Confirmed in the last second is confirmed: the device asks again only a few seconds later.
        $taken = $this->database->prepare(
            'UPDATE device_logins SET collected_at = CURRENT_TIMESTAMP(6)
             WHERE id = :id AND user_id IS NOT NULL AND collected_at IS NULL AND expires_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL 1 MINUTE)'
        );
        $taken->execute(['id' => $id]);
        $statement = $this->database->prepare('SELECT user_id, expires_at > CURRENT_TIMESTAMP(6) AS open FROM device_logins WHERE id = :id');
        $statement->execute(['id' => $id]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if ($taken->rowCount() === 1 && is_array($row)) {
            return (int) $row['user_id'];
        }
        return !is_array($row) ? 'refused' : ($row['user_id'] === null && (int) $row['open'] === 1 ? 'waiting' : 'expired');
    }

    private function digest(string $code): string
    {
        return hash_hmac('sha256', $code, $this->key);
    }
}
