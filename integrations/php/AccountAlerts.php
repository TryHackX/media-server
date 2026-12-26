<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use Throwable;

/** A letter to the owner of an account about a change somebody else could have made: the password, the address, the second factor, an administrator's rights. */
final class AccountAlerts
{
    public const SETTING = 'account_alerts';
    private const RANKS = ['user' => 0, 'admin' => 1, 'super_admin' => 2];

    public function __construct(private readonly PDO $database, private readonly Mailer $mailer, private readonly TwoFactor $twoFactor)
    {
    }

    /**
     * Makes the change and tells the owner what of it is worth knowing: the account before is compared with the account
     * after, so whatever way led to it, nothing is said of what did not happen. Without mail nothing is said at all.
     *
     * @template T
     * @param callable(): T $change
     * @return T
     */
    public function watch(int $userId, int $actorId, callable $change): mixed
    {
        $before = $this->facts($userId);
        $result = $change();
        if ($before !== null) {
            try {
                $this->tell($before, $userId, $userId === $actorId);
            } catch (Throwable $error) {
                // The change is made; a letter about it must not turn it into an error.
                error_log('TryHackX bridge: no letter about a change of an account: ' . $error->getMessage());
            }
        }
        return $result;
    }

    /** @param array<string, mixed> $before */
    private function tell(array $before, int $userId, bool $own): void
    {
        $after = $this->facts($userId);
        if ($after === null || $this->mailer->usesSpool() || (new AppSettings($this->database))->storedSetting(self::SETTING, '1') === '0') {
            return;
        }
        $what = array_keys(array_filter([
            'password' => $before['password_hash'] !== $after['password_hash'],
            'address' => $before['email'] !== $after['email'],
            'factor_on' => !$before['factor'] && $after['factor'],
            'factor_off' => $before['factor'] && !$after['factor'],
            $after['role'] . '_now' => self::RANKS[$after['role']] > self::RANKS[$before['role']],
            'only_' . $after['role'] => self::RANKS[$after['role']] < self::RANKS[$before['role']],
        ]));
        if ($what === []) {
            return;
        }
        $letter = AccountMail::accountChanged(AccountMail::languageOf($after['preferences_json']), (string) $after['username'], $what, $own, date('Y-m-d H:i T'));
        // The address before hears of a new one too: it may be the only place its owner still reads.
        foreach (array_unique([(string) $before['email'], (string) $after['email']]) as $address) {
            if (filter_var($address, FILTER_VALIDATE_EMAIL) !== false) {
                try {
                    $this->mailer->send($address, ...$letter);
                } catch (Throwable $error) {
                    error_log('TryHackX bridge: a letter about a change of an account did not go out: ' . $error->getMessage());
                }
            }
        }
    }

    /** @return array<string, mixed>|null */
    private function facts(int $userId): ?array
    {
        $statement = $this->database->prepare('SELECT username, email, password_hash, role, preferences_json FROM users WHERE id = :id');
        $statement->execute(['id' => $userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        return is_array($row) ? $row + ['factor' => $this->twoFactor->isEnabled($userId)] : null;
    }
}
