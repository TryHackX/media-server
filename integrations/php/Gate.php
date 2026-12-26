<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** Whether somebody may go on: the step-up ladder, and the proof that a person is there. */
final class Gate
{
    /** @param list<string> $visitor The subjects of a request nobody is signed in with. */
    public function __construct(
        private readonly StepUpGuard $ladder,
        private readonly CaptchaGuard $captcha,
        private readonly string $clientAddress,
        private readonly string $clientDigest,
        private readonly array $visitor
    ) {
    }

    /** Before anybody signs in. */
    public function admitVisitor(string $context, bool $mayBeAsked): void
    {
        if (!$this->ladder->admit($context, $this->visitor, null, $this->hasPass(), $mayBeAsked)) {
            throw $this->challenge(false);
        }
    }

    /** Counted, and refused past the limit, where the page could not show a question. */
    public function countVisitor(string $context): void
    {
        $this->ladder->admit($context, $this->visitor, null, false, false);
    }

    /** A form of the sign-in page with a ladder of its own: over the soft threshold a person must be there, and only then is it counted. */
    public function admitForm(string $context, bool $alwaysAsked, string $token): void
    {
        if (!$this->ladder->admit($context, $this->visitor, null, false)) {
            $this->requireHuman($context, $token);
            $this->ladder->admit($context, $this->visitor, null, true);
        } elseif ($alwaysAsked) {
            $this->requireHuman($context, $token);
        }
    }

    public function admitAccount(Identity $identity, string $context, bool $mayBeAsked = true): void
    {
        if (!$this->isExempt($identity)
            && !$this->ladder->admit($context, ['u:' . $identity->userId], $identity->userId, $this->hasPass(), $mayBeAsked)) {
            throw $this->challenge(true);
        }
    }

    public function assertNotBlocked(Identity $identity): void
    {
        if (!$this->isExempt($identity)) {
            $this->ladder->assertNotBlocked(['u:' . $identity->userId]);
        }
    }

    /** Hammering a closed door: enough of it blocks whoever does it. */
    public function strike(?int $userId = null): void
    {
        $this->ladder->strike('login', $this->visitor, $userId);
    }

    /** A form of the sign-in page that must come from a person: its own widget's token, or a pass earned earlier, which it spends. */
    public function requireHuman(string $flow, string $token): void
    {
        if ($token !== '' && $this->provider() === $this->captcha->signInProvider()) {
            try {
                $isHuman = $this->captcha->verify($this->captcha->signInProvider(), $token, $this->clientAddress, $flow);
            } catch (BridgeUnavailableException) {
                error_log('TryHackX bridge: the anti-bot provider ' . $this->captcha->signInProvider() . ' does not answer; asking for proof of work instead');
                $_SESSION['captcha_silent_until'] = time() + 900;
                throw $this->challenge(false);
            }
            if (!$isHuman) {
                $this->refuseRobot($flow);
            }
            return;
        }
        if (!$this->hasPass($this->provider())) {
            throw $this->challenge(false);
        }
        unset($_SESSION['stepup_pass']);
    }

    /** Trade a solved challenge for a pass. */
    public function earnPass(string $token): void
    {
        $provider = ($_SESSION['logged_in'] ?? null) === true ? 'pow' : $this->provider();
        if (!$this->captcha->verify($provider, $token, $this->clientAddress, 'step_up')) {
            $this->refuseRobot('captcha_pass');
        }
        $_SESSION['stepup_pass'] = [
            'until' => time() + $this->ladder->passSeconds(),
            'client' => $this->clientDigest,
            'provider' => $provider,
        ];
    }

    /** A line in the web server's error log, for the fail2ban jail that reads it (deploy/fail2ban/). */
    public function log(string $event, string $action): void
    {
        error_log(sprintf(
            'tryhackx-auth event=%s action=%s client=%s',
            $event,
            preg_replace('/[^a-z0-9_]/', '', strtolower($action)) ?: '-',
            substr($this->clientDigest, 0, 16)
        ));
    }

    /** Inside the application only proof of work can be shown: its content policy lets no third party's script in. */
    private function challenge(bool $inApplication): BridgeCaptchaRequiredException
    {
        return new BridgeCaptchaRequiredException(
            'Potwierdź, że nie jesteś robotem.',
            $this->captcha->publicConfig($inApplication ? 'pow' : $this->provider()) + ['action' => 'step_up']
        );
    }

    /** A provider that did not answer is replaced by proof of work, or nobody could sign in to switch it off. */
    private function provider(): string
    {
        return (int) ($_SESSION['captcha_silent_until'] ?? 0) > time() ? 'pow' : $this->captcha->signInProvider();
    }

    /** The ladder takes any pass; a form of the sign-in page only one earned with the page's own provider. */
    private function hasPass(?string $earnedWith = null): bool
    {
        $pass = $_SESSION['stepup_pass'] ?? null;
        return is_array($pass) && ($pass['client'] ?? null) === $this->clientDigest && (int) ($pass['until'] ?? 0) > time()
            && ($earnedWith === null || ($pass['provider'] ?? null) === $earnedWith);
    }

    private function isExempt(Identity $identity): bool
    {
        return $identity->isOperator() && $this->ladder->staffExempt();
    }

    private function refuseRobot(string $action): never
    {
        $this->log('captcha_failed', $action);
        throw new BridgeRequestException('Weryfikacja antybotowa nie powiodła się. Spróbuj ponownie.');
    }
}
