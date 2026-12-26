<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** What an account does with itself: its session, password, second factor, profile and preferences. */
final class AccountActions
{
    private const CONFIRMED_SECONDS = 600;

    private readonly AuditLog $trail;

    public function __construct(private readonly Context $context)
    {
        $this->trail = new AuditLog($context->database);
    }

    /** @return array<string, mixed> */
    public function session(Request $request, Identity $identity): array
    {
        $database = $this->context->database;
        return [
            'authenticated' => true,
            'user' => $identity->publicProfile(),
            'csrf_token' => $this->context->sessionBridge->csrfToken($_SESSION),
            'settings' => (new AppSettings($database))->settingsSnapshot(),
            'permissions' => (new PermissionGroups($database))->effective($identity->userId),
            'preferences' => (new Preferences($database))->preferences($identity),
        ];
    }

    /** @return array<string, mixed> */
    public function confirmPassword(Request $request, Identity $identity): array
    {
        $this->requirePassword($identity, $request->text('password', ''));
        if ($this->context->twoFactor->isEnabled($identity->userId)) {
            $this->requireCode($identity, $request);
        }
        $_SESSION['confirmed_until'] = time() + self::CONFIRMED_SECONDS;
        return ['success' => true];
    }

    /** @return array<string, mixed> */
    public function logout(Request $request, Identity $identity): array
    {
        // The row first, or the panel would list a browser that signed itself out until the row aged away.
        $this->context->sessionBridge->revokeCurrentSession(session_id() ?: '', $identity->userId);
        $this->context->sessions->end();
        return ['success' => true];
    }

    /** @return array<string, mixed> */
    public function profile(Request $request, Identity $identity): array
    {
        return ['account' => $this->profiles()->account($identity, $request->optionalText('username'))];
    }

    /** @return array<string, mixed> */
    public function entries(Request $request, Identity $identity): array
    {
        return ['entries' => $this->profiles()->accountEntries(
            $identity,
            $request->text('section', 'recent'),
            $request->text('kind', 'all'),
            $request->text('sort', 'newest'),
            $request->number('page', 1, 1, 10000),
            $request->number('limit', 20, 1, 100),
            $request->optionalText('username'),
            $request->text('random_seed', ''),
            $request->text('filter', 'all'),
            $request->text('query', '')
        )];
    }

    /** @return array<string, mixed> */
    public function search(Request $request, Identity $identity): array
    {
        return ['profiles' => $this->profiles()->profileSearch($identity, $request->text('query', ''))];
    }

    /** @return array<string, mixed> */
    public function visibility(Request $request, Identity $identity): array
    {
        return $this->profiles()->setProfileVisibility($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function preferences(Request $request, Identity $identity): array
    {
        return (new Preferences($this->context->database))->savePreferences($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function password(Request $request, Identity $identity): array
    {
        $new = $request->text('new_password', '');
        if (!hash_equals($new, $request->text('new_password_confirm', ''))) {
            throw new BridgeRequestException('Potwierdzenie hasła nie pasuje.');
        }
        $context = $this->context;
        $current = $request->text('current_password', '');
        $this->watched($identity, static fn () => $context->accounts->changePassword($identity->userId, $current, $new, $context->clientAddress, $context->sessionPrint()));
        $this->logOwnStep($identity, 'user.password_change');
        $context->sessionBridge->revokeOtherSessions(session_id() ?: '', $identity->userId, $identity->userId);
        return ['success' => true, 'guest_links' => (new GuestLinks($context->database))->countOpen($identity->userId)];
    }

    /**
     * Reports success whether or not the address was free, so it cannot be used to probe which mailboxes have accounts.
     *
     * @return array<string, mixed>
     */
    public function email(Request $request, Identity $identity): array
    {
        $context = $this->context;
        $result = $context->accounts->requestEmailChange(
            $identity->userId,
            $request->text('email', ''),
            $request->text('current_password', ''),
            $context->clientAddress,
            $context->sessionPrint()
        );
        $this->logOwnStep($identity, 'user.email_request');
        return ['success' => true, 'spooled' => $result['spooled']];
    }

    /** @return array<string, mixed> */
    public function secondFactor(Request $request, Identity $identity): array
    {
        return ['twofa' => $this->context->twoFactor->status($identity->userId) + [
            'required' => $this->context->mustHaveSecondFactor($identity->isOperator()),
        ]];
    }

    /**
     * Starts with the password: a borrowed session must not lock the owner out with a phone the owner has never seen.
     *
     * @return array<string, mixed>
     */
    public function beginSecondFactor(Request $request, Identity $identity): array
    {
        $this->requirePassword($identity, $request->text('current_password', ''));
        return $this->context->twoFactor->beginSetup($identity->userId, $identity->username, SignInActions::ISSUER);
    }

    /** @return array<string, mixed> */
    public function confirmSecondFactor(Request $request, Identity $identity): array
    {
        $context = $this->context;
        $code = $request->text('code', '');
        $codes = $context->accounts->checkCode(
            $identity->userId,
            $context->clientAddress,
            $context->deviceCookie,
            fn (): ?array => $this->watched($identity, static fn (): array => $context->twoFactor->confirmSetup($identity->userId, $code)) ?: null
        );
        if ($codes === null) {
            throw new BridgeRequestException('Nieprawidłowy kod.');
        }
        $this->logOwnStep($identity, 'user.twofa_enable');
        return ['recovery_codes' => $codes, 'twofa' => $context->twoFactor->status($identity->userId)];
    }

    /** @return array<string, mixed> */
    public function disableSecondFactor(Request $request, Identity $identity): array
    {
        $this->requirePassword($identity, $request->text('current_password', ''));
        $accepted = $this->requireCode($identity, $request);
        $this->watched($identity, fn (): bool => $this->context->twoFactor->disable($identity->userId));
        $this->logOwnStep($identity, 'user.twofa_disable', ['with' => $accepted]);
        return ['twofa' => $this->context->twoFactor->status($identity->userId)];
    }

    /** @return array<string, mixed> */
    public function newRecoveryCodes(Request $request, Identity $identity): array
    {
        $this->requirePassword($identity, $request->text('current_password', ''));
        $this->requireCode($identity, $request);
        $codes = $this->context->twoFactor->regenerateRecovery($identity->userId);
        $this->logOwnStep($identity, 'user.twofa_recovery');
        return ['recovery_codes' => $codes, 'twofa' => $this->context->twoFactor->status($identity->userId)];
    }

    /** @return array<string, mixed> */
    public function sessions(Request $request, Identity $identity): array
    {
        return ['sessions' => (new Sessions($this->context->database))->activeSessions(
            $identity,
            $request->optionalId('user_id'),
            $this->context->sessionPrint(),
            $this->context->sessions->idleSeconds
        )];
    }

    /**
     * Closing "everywhere else" must not close the browser asking for it.
     *
     * @return array<string, mixed>
     */
    public function revokeSessions(Request $request, Identity $identity): array
    {
        return (new Sessions($this->context->database))->revokeSessions($identity, ['keep_fingerprint' => $this->context->sessionPrint()] + $request->fields);
    }

    /**
     * A code from a television's screen: what it belongs to, and then, with `allow`, the answer.
     *
     * @return array<string, mixed>
     */
    public function answerDevice(Request $request, Identity $identity): array
    {
        $context = $this->context;
        $context->gate->admitAccount($identity, 'device_code');
        $logins = $context->deviceLogins();
        $allow = isset($request->fields['allow']) ? $request->flag('allow') : null;
        $asking = $logins->look($request->text('code'), $context->clientDigest);
        if ($allow === true && $identity->isOperator()) {
            $context->requireConfirmed($identity);
        }
        if ($allow !== null) {
            $logins->answer($asking['id'], $allow ? $identity->userId : null);
        }
        return ['device' => $asking['device'], 'nearby' => $asking['nearby']];
    }

    /** @return array<string, mixed> */
    public function digest(Request $request, Identity $identity): array
    {
        $digest = $this->letters();
        return ['digest' => $digest->subscription($identity->userId) + ($identity->isOperator() ? ['server' => $digest->status()] : [])];
    }

    /** @return array<string, mixed> */
    public function subscribe(Request $request, Identity $identity): array
    {
        $digest = $this->letters();
        $digest->subscribe($identity->userId, $request->text('frequency', 'off'));
        return ['success' => true, 'digest' => $digest->subscription($identity->userId)];
    }

    /** A change its owner hears of by mail. */
    private function watched(Identity $identity, callable $change): mixed
    {
        return $this->context->alerts()->watch($identity->userId, $identity->userId, $change);
    }

    private function profiles(): Profiles
    {
        return new Profiles($this->context->database);
    }

    private function letters(): LibraryDigest
    {
        return new LibraryDigest($this->context->database, $this->context->mailer(), $this->context->baseUrl());
    }

    private function requirePassword(Identity $identity, string $password): void
    {
        $this->context->accounts->requirePassword($identity->userId, $password, $this->context->clientAddress, $this->context->sessionPrint());
    }

    private function requireCode(Identity $identity, Request $request): string
    {
        $context = $this->context;
        $code = $request->text('code', '');
        return $context->accounts->checkCode(
            $identity->userId,
            $context->clientAddress,
            $context->deviceCookie,
            static fn (): ?string => $context->twoFactor->verify($identity->userId, $code)
        ) ?? throw new BridgeRequestException('Nieprawidłowy kod.');
    }

    /** @param array<string, mixed>|null $details */
    private function logOwnStep(Identity $identity, string $event, ?array $details = null): void
    {
        $this->trail->audit($identity->userId, $event, 'user', (string) $identity->userId, $details);
    }
}
