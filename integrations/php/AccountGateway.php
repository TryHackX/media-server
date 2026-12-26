<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use RuntimeException;

/** Owns sign-in, sign-up and activation for this application. */
final class AccountGateway
{
    /** Sign-in attempts allowed from one client inside the window. */
    private const LOGIN_ATTEMPT_LIMIT = 10;
    private const LOGIN_WINDOW_SECONDS = 900;
    /** Failed sign-ins one account may take inside the window from devices that have never signed in to it. */
    private const ACCOUNT_ATTEMPT_LIMIT = 20;
    /** Failures one device cookie may carry inside the window before it stops counting as known. */
    private const DEVICE_ATTEMPT_LIMIT = 10;
    /** How long a device stays known to an account after its last sign-in there. */
    public const DEVICE_COOKIE_TTL_SECONDS = 31536000;
    /** Wrong second-factor codes, or wrong current passwords, in the window: per client, and per account, device or session. */
    private const SECOND_FACTOR_LIMIT = 10;
    /** Sign-ups allowed from one client per day; deliberately strict. */
    private const REGISTER_ATTEMPT_LIMIT = 5;
    private const REGISTER_WINDOW_SECONDS = 86400;
    private const ACTIVATION_TTL_SECONDS = 86400;
    /** A link that sets a password: one asked for on the sign-in page, and one handed over by an administrator. */
    private const FORGOTTEN_TTL_SECONDS = 1800;
    private const INVITATION_TTL_SECONDS = 604800;
    /** Of `users u`: signed up, and never confirmed, opened by an operator, signed in to or switched off. */
    private const NEVER_OPENED = 'u.email_verified_at IS NULL AND u.disabled_at IS NULL AND u.last_login_at IS NULL';
    /** One password and username policy for every path that sets them (sign-up, self-service, admin panel). */
    public const MINIMUM_PASSWORD_LENGTH = 12;
    public const USERNAME_PATTERN = '/\A[A-Za-z0-9._-]{3,32}\z/D';
    public const USERNAME_RULE = 'Nazwa użytkownika może mieć 3-32 znaki: litery, cyfry, kropka, podkreślenie lub myślnik.';

    /**
     * @param string|null $deviceKey HMAC key for device cookies (raw bytes); without
     *   one no device is known and every failure counts towards the account limit.
     */
    public function __construct(
        private readonly PDO $database,
        private readonly Mailer $mailer,
        private readonly string $baseUrl = '/',
        private readonly ?string $deviceKey = null,
        private readonly int $answerFloorMilliseconds = 1200,
        private readonly string $digestKey = ''
    ) {
    }

    /**
     * The first step of signing in: limits, the password and the account's state.
     *
     * @return array<string, mixed>
     * @throws BridgeAccountStateException when the password is right and the account is closed
     */
    public function checkPassword(
        string $username,
        string $password,
        string $clientAddress,
        ?string $deviceCookie = null
    ): array {
        $client = $this->clientDigest($clientAddress);
        $row = null;
        if (self::couldBeAName($username)) {
            $statement = $this->database->prepare(
                'SELECT id, username, password_hash, role, is_guest, is_active, disabled_at, email, email_verified_at
                 FROM users WHERE username = :username LIMIT 1'
            );
            $statement->execute(['username' => $username]);
            $row = $statement->fetch(PDO::FETCH_ASSOC) ?: null;
        }
        $userId = $row === null ? null : (int) $row['id'];
        $device = $this->knownDevice($deviceCookie, $userId);
        if ($device !== null && $this->recentAttempts('login_device', $device) >= self::DEVICE_ATTEMPT_LIMIT) {
            $device = null;
        }
        $guess = [
            ...$this->enterGuess('login', $client, $username, 'Zbyt wiele nieudanych prób logowania z tego adresu.', perClient: self::LOGIN_ATTEMPT_LIMIT),
        ];
        try {
            array_push($guess, ...($device === null
                ? $this->enterGuess(
                    'login_account',
                    $client,
                    self::accountSubject($username, $userId),
                    'Zbyt wiele nieudanych prób logowania na to konto. Możesz zalogować się z urządzenia, na którym już się logowałeś.',
                    perIdentifier: self::ACCOUNT_ATTEMPT_LIMIT
                )
                : $this->enterGuess('login_device', $device, $username, 'Zbyt wiele nieudanych prób logowania.', perClient: self::DEVICE_ATTEMPT_LIMIT)));
        } catch (BridgeRateLimitException $limited) {
            $this->withdrawGuess($guess);
            throw $limited;
        }

        $hash = $row === null ? '' : (string) $row['password_hash'];
        $verified = password_verify($password, $hash !== '' ? $hash : self::placeholderHash(PASSWORD_BCRYPT_DEFAULT_COST));
        // Every answer takes one verification at today's cost, or its time says whether the account exists.
        for ($cost = password_get_info($hash)['options']['cost'] ?? PASSWORD_BCRYPT_DEFAULT_COST; $cost < PASSWORD_BCRYPT_DEFAULT_COST; $cost++) {
            password_verify($password, self::placeholderHash($cost));
        }
        if ($row === null || !$verified) {
            throw new BridgeAuthenticationException('Nieprawidłowy login lub hasło.');
        }
        $this->acceptGuess($guess);
        $this->assertOpen($row);

        if (password_needs_rehash($hash, PASSWORD_DEFAULT)) {
            $rehash = $this->database->prepare('UPDATE users SET password_hash = :hash WHERE id = :id');
            $rehash->execute(['hash' => password_hash($password, PASSWORD_DEFAULT), 'id' => (int) $row['id']]);
        }
        return $row;
    }

    /**
     * @param array<string, mixed> $row
     * @throws BridgeAccountStateException
     */
    private function assertOpen(array $row): void
    {
        if ($row['disabled_at'] !== null) {
            throw new BridgeAccountStateException('To konto jest wyłączone. Włączyć je może administrator.', 'account_disabled');
        }
        if ($this->activationRequired() && $row['email_verified_at'] === null) {
            throw new BridgeAccountStateException($this->mailer->usesSpool()
                ? 'To konto czeka, aż uruchomi je administrator.'
                : 'Konto nie zostało jeszcze potwierdzone. Otwórz link z listu, który wysłaliśmy.', 'account_pending');
        }
        if ((int) $row['is_active'] !== 1) {
            throw new BridgeAccountStateException('To konto jest wyłączone. Włączyć je może administrator.', 'account_disabled');
        }
    }

    /**
     * The account row again, for the second step of a sign-in: the state may have changed in the minutes between the
     * password and the code.
     *
     * @return array<string, mixed>
     */
    public function signInRow(int $userId): array
    {
        $statement = $this->database->prepare(
            'SELECT id, username, role, is_guest, is_active, disabled_at, email, email_verified_at
             FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new BridgeAuthenticationException('Konto nie istnieje.');
        }
        $this->assertOpen($row);
        return $row;
    }

    /**
     * Establish the session for an account that has passed every step.
     *
     * @param array<string, mixed> $session
     * @param array<string, mixed> $row
     */
    public function openSession(array &$session, array $row): Identity
    {
        $this->database->prepare('UPDATE users SET last_login_at = CURRENT_TIMESTAMP(6) WHERE id = :id')
            ->execute(['id' => (int) $row['id']]);

        // A fresh identifier for the new privilege level, before anything is bound.
        if (session_status() === PHP_SESSION_ACTIVE && !headers_sent()) {
            session_regenerate_id(true);
        }
        $session = [];
        $session['logged_in'] = true;
        $session['user_id'] = (int) $row['id'];
        $session['username'] = (string) $row['username'];

        return Identity::fromDatabaseRow($row);
    }

    /**
     * Create an unconfirmed account and send its activation link.
     *
     * @return array{status: string, spooled: bool}
     */
    public function register(string $username, string $email, string $password, string $clientAddress, string $language = 'pl'): array
    {
        if (!$this->registrationEnabled()) {
            throw new BridgeRequestException('Rejestracja jest wyłączona.');
        }
        self::assertUsername($username);
        $email = trim($email);
        if (filter_var($email, FILTER_VALIDATE_EMAIL) === false || strlen($email) > 254) {
            throw new BridgeRequestException('Nieprawidłowy adres e-mail.');
        }
        self::assertPassword($password);

        $this->enterGuess('register', $this->clientDigest($clientAddress), $email, 'Zbyt wiele rejestracji z tego adresu.', perClient: self::REGISTER_ATTEMPT_LIMIT);
        $requiresActivation = $this->activationRequired();
        $hash = password_hash($password, PASSWORD_DEFAULT);

        $nameOwner = $this->database->prepare('SELECT id FROM users WHERE username = :username LIMIT 1');
        $nameOwner->execute(['username' => $username]);
        $addressOwner = $this->database->prepare(
            'SELECT u.id, u.username, u.preferences_json,
                    u.is_active = 0 AND ' . self::NEVER_OPENED . ' AS is_waiting,
                    EXISTS (SELECT 1 FROM user_activation_tokens t WHERE t.user_id = u.id AND t.purpose = \'activation\'
                              AND t.consumed_at IS NULL AND t.expires_at > CURRENT_TIMESTAMP(6)) AS has_link
             FROM users u WHERE u.email = :email LIMIT 1'
        );
        $addressOwner->execute(['email' => $email]);
        $owner = $addressOwner->fetch(PDO::FETCH_ASSOC);
        // Somebody's slip of the finger, or somebody else's address given on purpose: once the link sent to it has
        // expired, an account nobody ever opened makes way for whoever gives the address now.
        $abandoned = is_array($owner) && (int) $owner['is_waiting'] === 1 && (int) $owner['has_link'] === 0 ? (int) $owner['id'] : null;
        $nameId = $nameOwner->fetchColumn();
        if (($nameId !== false && (int) $nameId !== $abandoned) || (is_array($owner) && $abandoned === null)) {
            return $this->alreadyTaken($username, $email, $owner, $requiresActivation, $language);
        }

        $this->database->beginTransaction();
        try {
            if ($abandoned !== null) {
                $this->database->prepare('DELETE FROM users WHERE id = :id')->execute(['id' => $abandoned]);
            }
            // Self-registered accounts join the system user group outright, so the group — not a NULL fallback — is
            // what governs their rights from day one.
            $insert = $this->database->prepare(
                'INSERT INTO users (username, email, password_hash, role, is_guest, is_active, permission_group_id, email_verified_at, preferences_json)
                 VALUES (:username, :email, :hash, \'user\', 0, :active,
                         (SELECT id FROM permission_groups WHERE slug = \'user\' AND is_system = 1 LIMIT 1),
                         IF(:verified = 1, CURRENT_TIMESTAMP(6), NULL), :preferences)'
            );
            $insert->execute([
                'username' => $username,
                'email' => $email,
                'hash' => $hash,
                'active' => $requiresActivation ? 0 : 1,
                'verified' => $requiresActivation ? 0 : 1,
                'preferences' => json_encode(['language' => $language], JSON_THROW_ON_ERROR),
            ]);
            $userId = (int) $this->database->lastInsertId();
            $token = $requiresActivation ? $this->issueToken($userId, 'activation') : null;
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            if ($error instanceof \PDOException && ($error->errorInfo[1] ?? null) === 1062) {
                // Somebody took the name or the address in the moment since it was free.
                $addressOwner->execute(['email' => $email]);
                return $this->alreadyTaken($username, $email, $addressOwner->fetch(PDO::FETCH_ASSOC), $requiresActivation, $language);
            }
            throw $error;
        }

        if ($token === null) {
            return ['status' => 'active', 'spooled' => false];
        }
        // The account exists from the commit above.
        $this->deliver(fn () => $this->sendActivation($email, $username, $token, $language));
        return ['status' => 'pending', 'spooled' => $this->mailer->usesSpool()];
    }

    /**
     * @param array<string, mixed>|false $owner whose address it is; false when only the name is taken
     * @return array{status: string, spooled: bool}
     */
    private function alreadyTaken(string $username, string $email, array|false $owner, bool $requiresActivation, string $language): array
    {
        if (!$requiresActivation) {
            // Usable at once, so sign-in shows whether it exists anyway: the answer says which of the two is taken.
            throw new BridgeRequestException($owner === false
                ? 'Ta nazwa użytkownika jest już zajęta.'
                : 'Ten adres e-mail ma już konto.');
        }
        $which = $owner === false ? 'name_taken' : ((int) $owner['is_waiting'] === 1 ? 'waiting' : 'has_account');
        // An account nobody has confirmed says nothing of whose address it is, so its language is not the reader's.
        $this->deliver(fn () => $this->mailer->send($email, ...AccountMail::letter(
            $which,
            $which === 'has_account' ? AccountMail::languageOf($owner['preferences_json']) : $language,
            ['name' => $owner === false ? $username : (string) $owner['username'], 'link' => $this->address('/login/')]
        )));
        return ['status' => 'pending', 'spooled' => $this->mailer->usesSpool()];
    }

    private function address(string $path): string
    {
        return rtrim($this->baseUrl, '/') . $path;
    }

    /** Send one message of the sign-up flow; a failure is logged, never thrown. */
    private function deliver(callable $send): bool
    {
        try {
            $send();
            return true;
        } catch (\Throwable $error) {
            error_log('TryHackX bridge: account mail not sent: ' . $error::class . ': ' . $error->getMessage());
            return false;
        }
    }

    /**
     * A link of one purpose with its account, unused and in time.
     *
     * @return array<string, mixed>
     */
    private function linkRow(string $token, string $purpose): array
    {
        // Expiry is decided by the database clock, the one that wrote it.
        $statement = $this->database->prepare(
            'SELECT t.id, t.user_id, t.payload, t.consumed_at, t.expires_at > CURRENT_TIMESTAMP(6) AS is_current, u.username, u.is_active, u.disabled_at
             FROM user_activation_tokens t
             INNER JOIN users u ON u.id = t.user_id
             WHERE t.token_hash = :hash AND t.purpose = :purpose
             LIMIT 1'
        );
        $statement->execute(['hash' => hash('sha256', $token), 'purpose' => $purpose]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        // A disabled account answers like an unknown link: switching an account off is the operator's call, and a link
        // does not undo it.
        if (!is_array($row) || $row['disabled_at'] !== null) {
            throw new CatalogItemNotFoundException('Ten link jest nieprawidłowy.');
        }
        if ($row['consumed_at'] !== null) {
            throw new BridgeRequestException('Ten link został już wykorzystany.');
        }
        if ((int) $row['is_current'] !== 1) {
            throw new BridgeRequestException('Ten link wygasł. Poproś o nowy.');
        }
        return $row;
    }

    /** The address where whoever opens it sets the password of an account, once. The one made before it stops working. */
    public function passwordLink(int $userId, int $seconds = self::INVITATION_TTL_SECONDS): string
    {
        $this->database->prepare(
            "UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6) WHERE user_id = :id AND purpose = 'password' AND consumed_at IS NULL"
        )->execute(['id' => $userId]);
        // Behind the "#", like the key of a guest link, it stands in no web server's log.
        return $this->address('/login/#password=' . $this->issueToken($userId, 'password', seconds: $seconds));
    }

    /** Mails a link for a new password to whoever has this address, without revealing whether anybody has. */
    public function forgottenPassword(string $email, string $clientAddress): void
    {
        $this->enterGuess('resend', $this->clientDigest($clientAddress), $email, 'Zbyt wiele próśb o link z tego adresu.', perClient: self::REGISTER_ATTEMPT_LIMIT);
        $this->takingAsLong(function () use ($email): void {
            $statement = $this->database->prepare(
                'SELECT id, username, email, preferences_json FROM users
                 WHERE email = :email AND email_verified_at IS NOT NULL AND is_active = 1 AND is_guest = 0 AND disabled_at IS NULL LIMIT 1'
            );
            $statement->execute(['email' => trim($email)]);
            $row = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($row)) {
                return;
            }
            $link = $this->passwordLink((int) $row['id'], self::FORGOTTEN_TTL_SECONDS);
            $this->deliver(fn () => $this->mailer->send((string) $row['email'], ...AccountMail::letter(
                'password',
                AccountMail::languageOf($row['preferences_json']),
                ['name' => (string) $row['username'], 'link' => $link, 'minutes' => intdiv(self::FORGOTTEN_TTL_SECONDS, 60)]
            )));
        });
    }

    /**
     * Whose password a link sets, and with `$password` sets it too: the account opens, everybody signed in to it is signed
     * out, and the second step of signing in stays as it was.
     */
    public function passwordByLink(string $token, ?string $password): string
    {
        $row = $this->linkRow($token, 'password');
        if ($password === null) {
            return (string) $row['username'];
        }
        self::assertPassword($password);
        $userId = (int) $row['user_id'];
        $hash = password_hash($password, PASSWORD_DEFAULT);
        $this->database->beginTransaction();
        try {
            $this->database->prepare(
                'UPDATE users SET password_hash = :hash, is_active = 1, email_verified_at = COALESCE(email_verified_at, CURRENT_TIMESTAMP(6))
                  WHERE id = :id AND disabled_at IS NULL'
            )->execute(['hash' => $hash, 'id' => $userId]);
            self::voidMailedLinks($this->database, $userId);
            (new SessionBridge($this->database))->revokeOtherSessions('', $userId, $userId);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return (string) $row['username'];
    }

    /** Consume an activation token and open the account. */
    public function activate(string $token): string
    {
        $row = $this->linkRow($token, 'activation');
        $this->database->beginTransaction();
        try {
            $this->database->prepare(
                'UPDATE users SET is_active = 1, email_verified_at = CURRENT_TIMESTAMP(6)
                  WHERE id = :id AND disabled_at IS NULL'
            )->execute(['id' => (int) $row['user_id']]);
            $this->database->prepare(
                'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6) WHERE id = :id'
            )->execute(['id' => (int) $row['id']]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return (string) $row['username'];
    }

    /** Issue a fresh activation link, without revealing whether the address exists. */
    public function resendActivation(string $email, string $clientAddress): bool
    {
        $this->enterGuess('resend', $this->clientDigest($clientAddress), $email, 'Zbyt wiele próśb o link z tego adresu.', perClient: self::REGISTER_ATTEMPT_LIMIT);

        return $this->takingAsLong(function () use ($email): bool {
            // Pending only: a disabled account gets no new link.
            $statement = $this->database->prepare(
                'SELECT id, username, email, preferences_json FROM users
                 WHERE email = :email AND email_verified_at IS NULL AND disabled_at IS NULL LIMIT 1'
            );
            $statement->execute(['email' => trim($email)]);
            $row = $statement->fetch(PDO::FETCH_ASSOC);
            if (!is_array($row)) {
                return false;
            }
            $this->database->prepare(
                'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6)
                 WHERE user_id = :id AND purpose = :purpose AND consumed_at IS NULL'
            )->execute(['id' => (int) $row['id'], 'purpose' => 'activation']);
            $token = $this->issueToken((int) $row['id'], 'activation');
            return $this->deliver(
                fn () => $this->sendActivation((string) $row['email'], (string) $row['username'], $token, AccountMail::languageOf($row['preferences_json']))
            );
        });
    }

    /**
     * An answer that is the same whether or not somebody has the address has to take the same time too: a message is
     * sent before the answer.
     *
     * @template T
     * @param callable(): T $work
     * @return T
     */
    private function takingAsLong(callable $work): mixed
    {
        $started = hrtime(true);
        try {
            return $work();
        } finally {
            $remaining = $this->answerFloorMilliseconds * 1000 - intdiv(hrtime(true) - $started, 1000);
            if ($remaining > 0) {
                usleep($remaining);
            }
        }
    }

    /**
     * Change the caller's password after re-verifying the current one.
     *
     * @throws BridgeRateLimitException after too many wrong guesses
     */
    public function changePassword(int $userId, string $currentPassword, string $newPassword, string $clientAddress, string $session): void
    {
        $this->requirePassword($userId, $currentPassword, $clientAddress, $session);
        self::assertPassword($newPassword);
        $hash = password_hash($newPassword, PASSWORD_DEFAULT);
        $this->database->beginTransaction();
        try {
            $this->database->prepare('UPDATE users SET password_hash = :hash WHERE id = :id')->execute(['hash' => $hash, 'id' => $userId]);
            self::voidMailedLinks($this->database, $userId);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
    }

    public static function voidMailedLinks(PDO $database, int $userId): void
    {
        $database->prepare(
            'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6) WHERE user_id = :id AND consumed_at IS NULL'
        )->execute(['id' => $userId]);
    }

    /**
     * Start an e-mail change: the new address gets a one-time confirmation link.
     *
     * @return array{spooled: bool, sent: bool}
     */
    public function requestEmailChange(int $userId, string $newEmail, string $currentPassword, string $clientAddress, string $session): array
    {
        $newEmail = trim($newEmail);
        if (filter_var($newEmail, FILTER_VALIDATE_EMAIL) === false || strlen($newEmail) > 254) {
            throw new BridgeRequestException('Nieprawidłowy adres e-mail.');
        }
        $this->requirePassword($userId, $currentPassword, $clientAddress, $session);
        $statement = $this->database->prepare('SELECT username, email, preferences_json FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (strcasecmp((string) $row['email'], $newEmail) === 0) {
            throw new BridgeRequestException('To jest już Twój obecny adres e-mail.');
        }
        // Throttle per account so this endpoint cannot be turned into a mail relay firing confirmation messages at
        // arbitrary addresses.
        $this->enterGuess('email_change', $this->clientDigest('user:' . $userId), (string) $userId, 'Zbyt wiele zmian adresu w ciągu doby.', perClient: self::REGISTER_ATTEMPT_LIMIT);
        $this->takingAsLong(fn () => $this->mailAboutNewAddress($userId, $row, $newEmail));
        return ['spooled' => $this->mailer->usesSpool()];
    }

    /** @param array<string, mixed> $row the account that asked */
    private function mailAboutNewAddress(int $userId, array $row, string $newEmail): void
    {
        $taken = $this->database->prepare('SELECT username, preferences_json FROM users WHERE email = :email LIMIT 1');
        $taken->execute(['email' => $newEmail]);
        $owner = $taken->fetch(PDO::FETCH_ASSOC);
        if (is_array($owner)) {
            $this->deliver(fn () => $this->mailer->send($newEmail, ...AccountMail::letter(
                'address_of_another',
                AccountMail::languageOf($owner['preferences_json']),
                ['name' => (string) $owner['username']]
            )));
            return;
        }
        $this->database->prepare(
            'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6)
             WHERE user_id = :id AND purpose = :purpose AND consumed_at IS NULL'
        )->execute(['id' => $userId, 'purpose' => 'email_change']);
        $token = $this->issueToken($userId, 'email_change', $newEmail);
        $language = AccountMail::languageOf($row['preferences_json']);
        $values = [
            'name' => (string) $row['username'],
            'link' => $this->address('/login/?email_change=' . rawurlencode($token)),
            'hours' => intdiv(self::ACTIVATION_TTL_SECONDS, 3600),
        ];
        $sent = $this->deliver(fn () => $this->mailer->send($newEmail, ...AccountMail::letter('address_change', $language, $values)));
        // The address the account has now hears about it as well: if somebody else is at the keyboard, this is the
        // only message its owner gets before the address — and with it every later "reset" — moves away.
        $oldEmail = is_string($row['email']) ? trim($row['email']) : '';
        if ($sent && $oldEmail !== '' && filter_var($oldEmail, FILTER_VALIDATE_EMAIL) !== false) {
            $this->deliver(fn () => $this->mailer->send($oldEmail, ...AccountMail::letter('address_change_notice', $language, $values)));
        }
    }

    /** Whose account a link of this purpose is about, whatever has become of the link; null for one never made. */
    public function ownerOfLink(string $token, string $purpose): ?int
    {
        $statement = $this->database->prepare('SELECT user_id FROM user_activation_tokens WHERE token_hash = :hash AND purpose = :purpose LIMIT 1');
        $statement->execute(['hash' => hash('sha256', $token), 'purpose' => $purpose]);
        $owner = $statement->fetchColumn();
        return $owner === false ? null : (int) $owner;
    }

    /** Consume an e-mail-change token and apply the new address. */
    public function confirmEmailChange(string $token): string
    {
        $row = $this->linkRow($token, 'email_change');
        if ((string) $row['payload'] === '' || (int) $row['is_active'] !== 1) {
            throw new CatalogItemNotFoundException('Ten link jest nieprawidłowy.');
        }
        $taken = $this->database->prepare(
            'SELECT 1 FROM users WHERE email = :email AND id <> :id LIMIT 1'
        );
        $taken->execute(['email' => $row['payload'], 'id' => (int) $row['user_id']]);
        if ($taken->fetchColumn() !== false) {
            throw new BridgeRequestException('Ten adres e-mail jest już zajęty.');
        }

        $this->database->beginTransaction();
        try {
            $this->database->prepare(
                'UPDATE users SET email = :email, email_verified_at = CURRENT_TIMESTAMP(6) WHERE id = :id'
            )->execute(['email' => $row['payload'], 'id' => (int) $row['user_id']]);
            $this->database->prepare(
                'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6) WHERE id = :id'
            )->execute(['id' => (int) $row['id']]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return (string) $row['username'];
    }

    /** Re-send an activation link for a specific pending account, on the operator's request from the panel. */
    public function adminResendActivation(int $userId): bool
    {
        $statement = $this->database->prepare(
            'SELECT id, username, email, preferences_json, email_verified_at, disabled_at FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $row = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($row)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        if ($row['email_verified_at'] !== null || $row['disabled_at'] !== null
            || !is_string($row['email']) || $row['email'] === '') {
            throw new BridgeRequestException('Konto nie oczekuje na aktywację albo nie ma adresu e-mail.');
        }
        $this->database->prepare(
            'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6)
             WHERE user_id = :id AND purpose = :purpose AND consumed_at IS NULL'
        )->execute(['id' => (int) $row['id'], 'purpose' => 'activation']);
        $token = $this->issueToken((int) $row['id'], 'activation');
        if (!$this->deliver(fn () => $this->sendActivation((string) $row['email'], (string) $row['username'], $token, AccountMail::languageOf($row['preferences_json'])))) {
            throw new BridgeRequestException('Nie udało się wysłać wiadomości. Sprawdź ustawienia poczty.');
        }
        return $this->mailer->usesSpool();
    }

    /**
     * The settings the security classes need (CaptchaGuard::settingKeys() and friends), read in one query.
     *
     * @param list<string> $keys
     * @return array<string, string>
     */
    public function securitySettings(array $keys): array
    {
        $values = [];
        if ($keys === []) {
            return $values;
        }
        try {
            $placeholders = implode(',', array_fill(0, count($keys), '?'));
            $statement = $this->database->prepare(
                "SELECT setting_key, setting_value FROM app_settings WHERE setting_key IN ({$placeholders})"
            );
            $statement->execute($keys);
            foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
                $values[(string) $row['setting_key']] = (string) $row['setting_value'];
            }
        } catch (\PDOException) {
            return $values;
        }
        return $values;
    }

    public function registrationEnabled(): bool
    {
        return $this->settingValue('registration_enabled', '0') === '1';
    }

    public function activationRequired(): bool
    {
        return $this->settingValue('registration_requires_activation', '1') === '1';
    }

    private function issueToken(int $userId, string $purpose, ?string $payload = null, int $seconds = self::ACTIVATION_TTL_SECONDS): string
    {
        $token = Encoding::base64Url(random_bytes(32));
        // Dated by the database, which is also the clock activate() reads it
        // with; PHP's clock runs in another time zone on this machine.
        $this->database->prepare(
            'INSERT INTO user_activation_tokens (user_id, purpose, token_hash, payload, expires_at)
             VALUES (:user_id, :purpose, :hash, :payload, DATE_ADD(CURRENT_TIMESTAMP(6), INTERVAL :ttl SECOND))'
        )->execute([
            'user_id' => $userId,
            'purpose' => $purpose,
            'hash' => hash('sha256', $token),
            'payload' => $payload,
            'ttl' => $seconds,
        ]);
        return $token;
    }

    private function sendActivation(string $email, string $username, string $token, string $language): void
    {
        $this->mailer->send($email, ...AccountMail::letter('activation', $language, [
            'name' => $username,
            'link' => $this->address('/login/?activate=' . rawurlencode($token)),
            'hours' => intdiv(self::ACTIVATION_TTL_SECONDS, 3600),
        ]));
    }

    private function settingValue(string $key, string $fallback): string
    {
        try {
            $statement = $this->database->prepare(
                'SELECT setting_value FROM app_settings WHERE setting_key = :key LIMIT 1'
            );
            $statement->execute(['key' => $key]);
            $value = $statement->fetchColumn();
        } catch (\PDOException) {
            return $fallback;
        }
        return is_string($value) && $value !== '' ? $value : $fallback;
    }

    /** A cookie that marks this browser as one the account has signed in on. */
    public function deviceCookieFor(int $userId): ?string
    {
        if ($this->deviceKey === null || $userId < 1) {
            return null;
        }
        $issued = (string) time();
        $nonce = Encoding::base64Url(random_bytes(16));
        return 'v1.' . $userId . '.' . $issued . '.' . $nonce . '.' . $this->deviceMac($userId, $issued, $nonce);
    }

    /** Digest of a valid device cookie for this account, or null. */
    private function knownDevice(?string $cookie, ?int $userId): ?string
    {
        if ($this->deviceKey === null || $cookie === null || $userId === null
            || preg_match('/\Av1\.([1-9][0-9]{0,18})\.([0-9]{1,12})\.([A-Za-z0-9_-]{22})\.([A-Za-z0-9_-]{43})\z/D', $cookie, $parts) !== 1
            || (int) $parts[1] !== $userId) {
            return null;
        }
        $age = time() - (int) $parts[2];
        if ($age < -300 || $age > self::DEVICE_COOKIE_TTL_SECONDS
            || !hash_equals($this->deviceMac($userId, $parts[2], $parts[3]), $parts[4])) {
            return null;
        }
        return hash('sha256', 'device|' . $parts[3]);
    }

    private function deviceMac(int $userId, string $issued, string $nonce): string
    {
        return Encoding::base64Url(hash_hmac('sha256', "device|v1|{$userId}|{$issued}|{$nonce}", (string) $this->deviceKey, true));
    }

    /**
     * Counted before it is checked: guesses sent at one moment would otherwise all see the count from before them.
     *
     * @return list<int> for acceptGuess() once it proved right
     * @throws BridgeRateLimitException
     */
    private function enterGuess(string $kind, string $client, string $identifier, string $refusal, ?int $perClient = null, ?int $perIdentifier = null): array
    {
        $identifier = mb_substr(mb_scrub($identifier, 'UTF-8'), 0, 191, 'UTF-8');
        $this->database->prepare('INSERT INTO auth_attempts (kind, client_hash, identifier, succeeded) VALUES (:kind, :client, :identifier, 0)')
            ->execute(['kind' => $kind, 'client' => $client, 'identifier' => $identifier]);
        $guess = [(int) $this->database->lastInsertId()];
        $wait = max(
            $perClient === null ? 0 : $this->secondsOver($kind, 'client_hash', $client, $perClient),
            $perIdentifier === null ? 0 : $this->secondsOver($kind, 'identifier', $identifier, $perIdentifier)
        );
        if ($wait > 0) {
            $this->withdrawGuess($guess);
            throw new BridgeRateLimitException($refusal, $wait);
        }
        return $guess;
    }

    /** @param list<int> $guess */
    private function acceptGuess(array $guess): void
    {
        $this->database->exec('UPDATE auth_attempts SET succeeded = 1 WHERE id IN (' . implode(', ', $guess) . ')');
    }

    /** @param list<int> $guess */
    private function withdrawGuess(array $guess): void
    {
        $this->database->exec('DELETE FROM auth_attempts WHERE id IN (' . implode(', ', $guess) . ')');
    }

    private function secondsOver(string $kind, string $column, string $value, int $limit): int
    {
        $statement = $this->database->prepare(
            "SELECT TIMESTAMPDIFF(SECOND, CURRENT_TIMESTAMP(6), DATE_ADD(created_at, INTERVAL :window SECOND)) FROM auth_attempts
              WHERE kind = :kind AND {$column} = :value AND succeeded = 0
                AND created_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :window_again SECOND)
              ORDER BY created_at DESC, id DESC LIMIT 1 OFFSET {$limit}"
        );
        $window = self::window($kind);
        $statement->execute(['window' => $window, 'kind' => $kind, 'value' => $value, 'window_again' => $window]);
        $left = $statement->fetchColumn();
        return $left === false ? 0 : max(1, (int) $left + 1);
    }

    private static function window(string $kind): int
    {
        return str_starts_with($kind, 'login') ? self::LOGIN_WINDOW_SECONDS : self::REGISTER_WINDOW_SECONDS;
    }

    private static function placeholderHash(int $cost): string
    {
        return sprintf('$2y$%02d$', $cost) . str_repeat('.', 53);
    }

    /** The database ignores invisible characters in a name, so "ola" with a hundred of them would find the account "ola". */
    private static function couldBeAName(string $username): bool
    {
        return mb_check_encoding($username, 'UTF-8') && mb_strlen($username, 'UTF-8') <= 191 && preg_match('/\p{C}/u', $username) !== 1;
    }

    /** What the per-account limit is kept under. */
    private static function accountSubject(string $username, ?int $userId): string
    {
        return $userId !== null
            ? 'user:' . $userId
            : mb_strtolower(trim(mb_scrub($username, 'UTF-8')), 'UTF-8');
    }

    /** One password policy for every form that sets one (sign-up, "Moje konto", the panel). */
    public const MAXIMUM_PASSWORD_BYTES = 4096;

    /** The least is counted in characters, here, in accounts.py and in the installers: in bytes, six letters "ż" passed for twelve. */
    public static function assertPassword(string $password): void
    {
        if (str_contains($password, "\0")) {
            throw new BridgeRequestException('Hasło zawiera znak, którego nie można użyć.');
        }
        if (mb_strlen($password, 'UTF-8') < self::MINIMUM_PASSWORD_LENGTH) {
            throw new BridgeRequestException('Hasło musi mieć co najmniej 12 znaków.');
        }
        if (strlen($password) > self::MAXIMUM_PASSWORD_BYTES) {
            throw new BridgeRequestException('Hasło jest za długie.');
        }
    }

    /** Recent failures of one kind, by client digest or — for the account limit — by the identifier the attempt was recorded under. */
    private function recentAttempts(string $kind, string $clientHash, bool $byIdentifier = false): int
    {
        $column = $byIdentifier ? 'identifier' : 'client_hash';
        $statement = $this->database->prepare(
            "SELECT COUNT(*) FROM auth_attempts
             WHERE kind = :kind AND {$column} = :client AND succeeded = 0
               AND created_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL :window SECOND)"
        );
        $statement->bindValue(':kind', $kind, PDO::PARAM_STR);
        $statement->bindValue(':client', $clientHash, PDO::PARAM_STR);
        $statement->bindValue(':window', self::window($kind), PDO::PARAM_INT);
        $statement->execute();
        return (int) $statement->fetchColumn();
    }

    /**
     * A device the account knows is counted by itself, or whoever learned the password could keep the owner out with
     * wrong codes.
     *
     * @template T
     * @param callable(): (T|null) $check null when the code is wrong
     * @return T|null
     * @throws BridgeRateLimitException
     */
    public function checkCode(int $userId, string $clientAddress, ?string $deviceCookie, callable $check): mixed
    {
        $device = $this->knownDevice($deviceCookie, $userId);
        $guess = $this->enterGuess(
            'login_2fa',
            $this->clientDigest($clientAddress),
            $device === null ? 'user:' . $userId : 'device:' . $device,
            'Zbyt wiele złych kodów.',
            perClient: self::SECOND_FACTOR_LIMIT,
            perIdentifier: self::SECOND_FACTOR_LIMIT
        );
        $accepted = $check();
        if ($accepted !== null) {
            $this->acceptGuess($guess);
        }
        return $accepted;
    }

    /**
     * Never counted for the whole account: somebody else's guesses must not keep the owner from changing the password.
     *
     * @throws BridgeRequestException when it is wrong
     * @throws BridgeRateLimitException
     */
    public function requirePassword(int $userId, string $password, string $clientAddress, string $session): void
    {
        $guess = $this->enterGuess(
            'login_password',
            $this->clientDigest($clientAddress),
            'session:' . $session,
            'Zbyt wiele razy podano złe hasło.',
            perClient: self::SECOND_FACTOR_LIMIT,
            perIdentifier: self::SECOND_FACTOR_LIMIT
        );
        $statement = $this->database->prepare('SELECT password_hash FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $hash = $statement->fetchColumn();
        if (!is_string($hash) || $password === '' || !password_verify($password, $hash)) {
            throw new BridgeRequestException('Obecne hasło jest nieprawidłowe.');
        }
        $this->acceptGuess($guess);
    }

    /**
     * The digest a client is known by everywhere (never the address itself): of the IPv4 address, or of the IPv6 /64 the
     * address belongs to (TrustedProxy::limitKey says why).
     */
    public function clientDigest(string $address): string
    {
        return hash_hmac('sha256', 'auth|' . TrustedProxy::limitKey($address), $this->digestKey);
    }

    /** The digest of a device cookie this installation issued and that is still good, whichever account it is for; null for anything else. */
    public function deviceDigest(?string $cookie): ?string
    {
        if ($cookie === null || preg_match('/\Av1\.([1-9][0-9]{0,18})\./', $cookie, $parts) !== 1) {
            return null;
        }
        return $this->knownDevice($cookie, (int) $parts[1]);
    }

    /** Whether a sign-in in "after N failures" mode must first prove a person is there. */
    public function loginChallengeDue(string $username, string $clientAddress, ?string $deviceCookie, int $threshold): bool
    {
        if ($this->recentAttempts('login', $this->clientDigest($clientAddress)) >= $threshold) {
            return true;
        }
        $userId = false;
        if (self::couldBeAName($username)) {
            $statement = $this->database->prepare('SELECT id FROM users WHERE username = :username LIMIT 1');
            $statement->execute(['username' => $username]);
            $userId = $statement->fetchColumn();
        }
        $resolved = $userId === false ? null : (int) $userId;
        if ($this->knownDevice($deviceCookie, $resolved) !== null) {
            return false;
        }
        return $this->recentAttempts('login_account', self::accountSubject($username, $resolved), true) >= $threshold;
    }

    private static function assertUsername(string $username): void
    {
        if (preg_match(self::USERNAME_PATTERN, $username) !== 1) {
            throw new BridgeRequestException(self::USERNAME_RULE);
        }
    }
}
