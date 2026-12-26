<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** Signing in and signing up: everything that happens before there is an account to ask about. */
final class SignInActions
{
    public const ISSUER = 'TryHackX Media';
    private const TICKET_SECONDS = 300;

    public function __construct(private readonly Context $context)
    {
    }

    /** @return array<string, mixed> */
    public function state(): array
    {
        $context = $this->context;
        $signedInAs = null;
        if (($_SESSION['logged_in'] ?? null) === true) {
            try {
                $signedInAs = $context->sessionBridge->resume($_SESSION, session_id() ?: '', $context->userAgent, $context->sessions->idleSeconds)->userId;
            } catch (BridgeAuthenticationException) {
            }
        }
        return [
            'authenticated' => $signedInAs !== null,
            'user_id' => $signedInAs,
            'registration_enabled' => $context->accounts->registrationEnabled(),
            'requires_activation' => $context->accounts->activationRequired(),
            'sends_mail' => !$context->mailer()->usesSpool(),
            'captcha' => [
                'provider' => $context->captcha->provider(),
                'site_key' => $context->captcha->siteKey(),
                'login' => $context->captcha->protects('login'),
                'register' => $context->captcha->protects('register'),
            ],
            'csrf_token' => $context->sessionBridge->csrfToken($_SESSION),
        ];
    }

    /** @return array<string, mixed> */
    public function challenge(): array
    {
        return ['challenge' => $this->context->proofOfWork->challenge()];
    }

    /** @return array<string, mixed> */
    public function pass(Request $request): array
    {
        $this->context->gate->earnPass($request->text('token', ''));
        return ['success' => true];
    }

    /** @return array<string, mixed> */
    public function login(Request $request): array
    {
        $context = $this->context;
        foreach ($context->config['proxy']['unreadable'] ?? [] as $entry) {
            error_log("TryHackX bridge: [proxy] trusted has an address nobody can read ({$entry}), so all visitors behind that proxy count as one");
        }
        $username = $request->text('username', '');
        $untilClosed = $request->flag('until_closed');
        $touch = $request->flag('touch');
        // "always": the form's own widget; "after N failures": asked only once this client (or, from an unknown device,
        // this account) has failed N times.
        if ($context->captcha->protects('login')
            || ($context->captcha->loginMode() === 'after'
                && $context->accounts->loginChallengeDue($username, $context->clientAddress, $context->deviceCookie, $context->captcha->loginAfter()))) {
            $context->gate->requireHuman('login', $request->text('captcha_token', ''));
        }
        try {
            $row = $context->accounts->checkPassword($username, $request->text('password', ''), $context->clientAddress, $context->deviceCookie);
        } catch (BridgeRateLimitException $limited) {
            $context->gate->strike();
            $context->gate->log('login_limited', $request->action);
            throw $limited;
        } catch (BridgeAuthenticationException $refused) {
            $context->gate->log('login_failed', $request->action);
            throw $refused;
        }
        $userId = (int) $row['id'];
        $context->sessionBridge->leave($_SESSION, session_id() ?: '');
        $hasSecondFactor = $context->twoFactor->isEnabled($userId);
        $mustSetUp = !$hasSecondFactor && $context->mustHaveSecondFactor(Identity::fromDatabaseRow($row)->isOperator());
        if (!$hasSecondFactor && !$mustSetUp) {
            return $this->finish($context->accounts->openSession($_SESSION, $row), $untilClosed, $touch);
        }
        // The password was right; the session opens only after the code.
        if (session_status() === PHP_SESSION_ACTIVE && !headers_sent()) {
            session_regenerate_id(true);
        }
        unset($_SESSION['stepup_pass']);
        $_SESSION['twofa_ticket'] = ['user_id' => $userId, 'expires' => time() + self::TICKET_SECONDS, 'setup' => $mustSetUp, 'until_closed' => $untilClosed];
        return [
            'success' => false,
            'two_factor' => $mustSetUp ? 'setup' : 'code',
            'csrf_token' => $context->sessionBridge->csrfToken($_SESSION),
        ] + ($mustSetUp ? $context->twoFactor->beginSetup($userId, (string) $row['username'], self::ISSUER) : []);
    }

    /** @return array<string, mixed> */
    public function secondFactor(Request $request): array
    {
        $context = $this->context;
        $ticket = $_SESSION['twofa_ticket'] ?? null;
        if (!is_array($ticket) || (int) ($ticket['expires'] ?? 0) < time()) {
            unset($_SESSION['twofa_ticket']);
            throw new BridgeRequestException('Logowanie wygasło. Zaloguj się ponownie.');
        }
        $touch = $request->flag('touch');
        $code = $request->text('code', '');
        $userId = (int) $ticket['user_id'];
        $setup = ($ticket['setup'] ?? false) === true;
        $recoveryCodes = [];
        try {
            $accepted = $context->accounts->checkCode($userId, $context->clientAddress, $context->deviceCookie, static function () use ($context, $userId, $code, $setup, &$recoveryCodes): ?string {
                if (!$setup) {
                    return $context->twoFactor->verify($userId, $code);
                }
                $recoveryCodes = $context->alerts()->watch($userId, $userId, static fn (): array => $context->twoFactor->confirmSetup($userId, $code));
                return $recoveryCodes === [] ? null : 'totp';
            });
        } catch (BridgeRateLimitException $limited) {
            // Too many wrong codes: back to the password.
            unset($_SESSION['twofa_ticket']);
            $context->gate->strike($userId);
            $context->gate->log('login_limited', $request->action);
            throw $limited;
        }
        if ($accepted === null) {
            $context->gate->log('second_factor_failed', $request->action);
            throw new BridgeRequestException('Nieprawidłowy kod.');
        }
        unset($_SESSION['twofa_ticket']);
        $identity = $context->accounts->openSession($_SESSION, $context->accounts->signInRow($userId));
        $trail = new AuditLog($context->database);
        if ($setup) {
            $trail->audit($userId, 'user.twofa_enable', 'user', (string) $userId, ['at_sign_in' => true]);
        } elseif ($accepted === 'recovery') {
            $trail->audit($userId, 'user.twofa_recovery_used', 'user', (string) $userId, [
                'left' => $context->twoFactor->status($userId)['recovery_left'],
            ]);
        }
        return $this->finish($identity, ($ticket['until_closed'] ?? false) === true, $touch) + ($recoveryCodes === [] ? [] : ['recovery_codes' => $recoveryCodes]);
    }

    public function askForDeviceCode(Request $request): never
    {
        $context = $this->context;
        $context->gate->countVisitor('device_code');
        $asked = $context->deviceLogins()->ask(SessionBridge::deviceLabel($context->userAgent, $request->flag('touch')), $context->clientDigest);
        $_SESSION['device_login'] = $asked['id'];
        Response::json(201, ['code' => $asked['code'], 'expires_in' => DeviceLogins::LIFETIME_SECONDS]);
    }

    /** @return array<string, mixed> */
    public function collectDeviceLogin(Request $request): array
    {
        $context = $this->context;
        $touch = $request->flag('touch');
        $asked = $_SESSION['device_login'] ?? null;
        $answer = is_int($asked) ? $context->deviceLogins()->collect($asked) : 'expired';
        if (is_string($answer)) {
            return ['state' => $answer];
        }
        unset($_SESSION['device_login']);
        $context->sessionBridge->leave($_SESSION, session_id() ?: '');
        $identity = $context->accounts->openSession($_SESSION, $context->accounts->signInRow($answer));
        (new AuditLog($context->database))->audit($answer, 'user.device_login', 'user', (string) $answer, [
            'device' => SessionBridge::deviceLabel($context->userAgent, $touch),
        ]);
        return $this->finish($identity, false, $touch) + ['state' => 'signed_in'];
    }

    /** @return array<string, mixed> */
    public function register(Request $request): array
    {
        $context = $this->context;
        $username = $request->text('username', '');
        $context->gate->admitForm('register', $context->captcha->protects('register'), $request->text('captcha_token', ''));
        // A name already taken is answered like a new one, and is no new account.
        $taken = $this->accountNumber($username) !== null;
        $result = $context->accounts->register(
            $username,
            $request->text('email', ''),
            $request->text('password', ''),
            $context->clientAddress,
            AccountMail::language($request->text('language', ''))
        );
        if (!$taken) {
            $this->logOwnStep($username, 'user.register');
        }
        Response::json(201, ['success' => true] + $result);
    }

    /** @return array<string, mixed> */
    public function activate(Request $request): array
    {
        $username = $this->context->accounts->activate($request->text('token', ''));
        $this->logOwnStep($username, 'user.activate_link');
        return ['success' => true, 'username' => $username];
    }

    /**
     * The link from the mailbox must work in a browser with no session.
     *
     * @return array<string, mixed>
     */
    public function confirmEmail(Request $request): array
    {
        $token = $request->text('token', '');
        $accounts = $this->context->accounts;
        $owner = $accounts->ownerOfLink($token, 'email_change') ?? 0;
        $username = $this->context->alerts()->watch($owner, $owner, static fn (): string => $accounts->confirmEmailChange($token));
        $this->logOwnStep($username, 'user.email_change');
        return ['success' => true, 'username' => $username];
    }

    /**
     * Always reports success: whether an address is registered must not leak.
     *
     * @return array<string, mixed>
     */
    public function resendActivation(Request $request): array
    {
        $this->context->gate->admitForm('resend', false, $request->text('captcha_token', ''));
        $this->context->accounts->resendActivation($request->text('email', ''), $this->context->clientAddress);
        return ['success' => true];
    }

    /**
     * Always reports success, as the one above does.
     *
     * @return array<string, mixed>
     */
    public function forgottenPassword(Request $request): array
    {
        $this->context->gate->admitForm('resend', false, $request->text('captcha_token', ''));
        $this->context->accounts->forgottenPassword($request->text('email', ''), $this->context->clientAddress);
        return ['success' => true];
    }

    /**
     * Whose password a link sets; with a password in the request it is set.
     *
     * @return array<string, mixed>
     */
    public function passwordByLink(Request $request): array
    {
        $password = $request->optionalText('password');
        if ($password !== null && !hash_equals($password, $request->text('password_confirm', ''))) {
            throw new BridgeRequestException('Hasła nie są identyczne.');
        }
        $token = $request->text('token', '');
        $accounts = $this->context->accounts;
        $owner = $accounts->ownerOfLink($token, 'password') ?? 0;
        $username = $this->context->alerts()->watch($owner, $owner, static fn (): string => $accounts->passwordByLink($token, $password));
        if ($password !== null) {
            $this->logOwnStep($username, 'user.password_by_link');
        }
        return ['success' => true, 'username' => $username];
    }

    /**
     * The last part of every sign-in, after the password and (when it is on) the second factor.
     *
     * @return array<string, mixed>
     */
    private function finish(Identity $identity, bool $untilClosed, bool $touch): array
    {
        $context = $this->context;
        $context->sessionBridge->bindSession($_SESSION, $identity->userId);
        $context->sessions->keep($_SESSION, $untilClosed);
        $_SESSION['touch'] = $touch;
        $deviceCookie = $context->accounts->deviceCookieFor($identity->userId);
        if ($deviceCookie !== null) {
            setcookie($context->deviceCookieName(), $deviceCookie, [
                'expires' => time() + AccountGateway::DEVICE_COOKIE_TTL_SECONDS,
                'path' => '/',
                'secure' => $context->isHttps,
                'httponly' => true,
                'samesite' => 'Strict',
            ]);
        }
        // Recorded now and not on the next call, so a browser that signs in and sits idle is among the open sessions.
        $context->sessionBridge->trackSession($_SESSION, $identity, session_id() ?: '', $context->userAgent, $context->sessions->idleSeconds);
        return [
            'success' => true,
            'user' => ['username' => $identity->username, 'role' => $identity->role],
            'csrf_token' => $context->sessionBridge->csrfToken($_SESSION),
        ];
    }

    private function accountNumber(string $username): ?int
    {
        $statement = $this->context->database->prepare('SELECT id FROM users WHERE username = :username LIMIT 1');
        $statement->execute(['username' => $username]);
        $id = $statement->fetchColumn();
        return $id === false ? null : (int) $id;
    }

    /** A step taken without a session (a sign-up, a link from the mailbox) is the account's own. */
    private function logOwnStep(string $username, string $event): void
    {
        $id = $this->accountNumber($username);
        if ($id !== null) {
            (new AuditLog($this->context->database))->audit($id, $event, 'user', (string) $id);
        }
    }
}
