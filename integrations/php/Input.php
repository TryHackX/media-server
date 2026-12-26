<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** What a request may say: each check gives the value back in its own type, or refuses the request. */
final class Input
{
    public const MOST_AT_ONCE = 1000;

    /**
     * The files a request names, one (`media_item_id`) or many (`media_item_ids`), each once and in its order.
     *
     * @param array<string, mixed> $payload
     * @return non-empty-list<int>
     */
    public static function itemIds(array $payload): array
    {
        $ids = $payload['media_item_ids'] ?? [$payload['media_item_id'] ?? null];
        if (!is_array($ids) || $ids === [] || count($ids) > self::MOST_AT_ONCE) {
            throw new BridgeRequestException();
        }
        return array_values(array_unique(array_map(self::positiveId(...), $ids)));
    }

    public static function positiveId(mixed $value): int
    {
        if (is_int($value) && $value > 0) {
            return $value;
        }
        throw new BridgeRequestException();
    }

    /** @param int $maximum in characters, as the form and the column count them */
    public static function optionalText(mixed $value, int $maximum): ?string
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
    public static function clippedText(mixed $value, int $maximum): string
    {
        if (!is_string($value) || preg_match('//u', $value) !== 1) {
            return '';
        }
        return mb_substr(trim((string) preg_replace('/[\x00-\x1F\x7F]+/u', ' ', $value)), 0, $maximum, 'UTF-8');
    }

    public static function optionalString(mixed $value): ?string
    {
        return is_string($value) && trim($value) !== '' ? trim($value) : null;
    }

    /** @param array<int, string> $allowed */
    public static function enumValue(mixed $value, array $allowed): string
    {
        if (!is_string($value) || !in_array($value, $allowed, true)) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        return $value;
    }

    public static function boundedNumber(mixed $value, float $minimum, float $maximum, bool $integer): int|float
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

    public static function optionalDate(mixed $value): ?string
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

    public static function unboundedMaximum(mixed $value, int|float $fallback): int|float
    {
        $number = is_int($value) || is_float($value) ? $value : 0;
        return $number == 0 ? $fallback : $number;
    }

    /** Same rules as self-registration, so an operator cannot mint a name the sign-in form would reject. */
    public static function username(mixed $value): string
    {
        $username = self::optionalText($value, 191);
        if ($username === null || preg_match(AccountGateway::USERNAME_PATTERN, $username) !== 1) {
            throw new BridgeRequestException(AccountGateway::USERNAME_RULE);
        }
        return $username;
    }

    /** The same rule as sign-up and the account page (AccountGateway::assertPassword). */
    public static function password(mixed $value): string
    {
        if (!is_string($value)) {
            throw new BridgeRequestException('Hasło musi mieć co najmniej 12 znaków.');
        }
        AccountGateway::assertPassword($value);
        return $value;
    }

    public static function role(mixed $value): string
    {
        if (!is_string($value) || !in_array($value, ['user', 'admin', 'super_admin'], true)) {
            throw new BridgeRequestException();
        }
        return $value;
    }

    /** @param array<string, int|float|string> $params */
    public static function bindParams(PDOStatement $statement, array $params): void
    {
        foreach ($params as $key => $value) {
            $statement->bindValue(':' . $key, $value, is_int($value) ? PDO::PARAM_INT : PDO::PARAM_STR);
        }
    }

    /** Binds the reader wherever the statement names them (see collectionItemFrom: joins come and go). */
    public static function bindIdentity(PDOStatement $statement, Identity $identity): void
    {
        foreach ([':rating_user_id', ':playback_user_id'] as $placeholder) {
            if (str_contains($statement->queryString, $placeholder)) {
                $statement->bindValue($placeholder, $identity->userId, PDO::PARAM_INT);
            }
        }
    }
}
