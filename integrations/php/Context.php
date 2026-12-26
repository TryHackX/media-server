<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use RuntimeException;

/** What every action works with: the configuration, the database, and who asks from where. */
final class Context
{
    public readonly PDO $database;
    public readonly bool $isHttps;
    public readonly string $remoteAddress;
    /** @var list<string> */
    public readonly array $trustedProxies;
    /** The visitor's own address, also behind a proxy: limits are counted by it. */
    public readonly string $clientAddress;
    public readonly string $clientDigest;
    public readonly string $userAgent;
    public readonly ?string $deviceCookie;
    /** @var array<string, string|null> */
    public readonly array $security;
    public readonly SessionBridge $sessionBridge;
    public readonly SessionStore $sessions;
    public readonly AccountGateway $accounts;
    public readonly CaptchaGuard $captcha;
    public readonly ProofOfWork $proofOfWork;
    public readonly StepUpGuard $ladder;
    public readonly TwoFactor $twoFactor;
    public readonly Gate $gate;

    /** @param array<string, mixed> $config */
    public function __construct(public readonly array $config)
    {
        $this->remoteAddress = self::header('REMOTE_ADDR') ?? '';
        $this->trustedProxies = is_array($config['proxy']['trusted'] ?? null) ? $config['proxy']['trusted'] : [];
        $this->isHttps = TrustedProxy::isHttps(
            $this->remoteAddress,
            isset($_SERVER['HTTPS']) && strtolower((string) $_SERVER['HTTPS']) !== 'off',
            self::header('HTTP_X_FORWARDED_PROTO'),
            $this->trustedProxies
        );
        $localHttp = getenv('TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL') === '1' && in_array($this->remoteAddress, ['127.0.0.1', '::1'], true);
        if (($config['session']['require_https'] ?? true) === true && !$this->isHttps && !$localHttp) {
            throw new BridgeRequestException('Ten endpoint wymaga HTTPS.');
        }

        $this->database = Database::open($this->value('database', 'dsn'), $this->value('database', 'user'), $this->value('database', 'password'));
        Response::clock($this->database);
        $this->clientAddress = TrustedProxy::clientAddress($this->remoteAddress, self::header('HTTP_X_FORWARDED_FOR'), $this->trustedProxies);
        $this->userAgent = self::header('HTTP_USER_AGENT') ?? '';
        $this->accounts = new AccountGateway(
            $this->database,
            $this->mailer(),
            $this->baseUrl(),
            $this->derivedKey('tryhackx-device-cookie:v1'),
            digestKey: $this->derivedKey('tryhackx-client-digest:v1')
        );
        $this->clientDigest = $this->accounts->clientDigest($this->clientAddress);
        $this->security = $this->accounts->securitySettings(
            [...CaptchaGuard::settingKeys(), ...StepUpGuard::settingKeys(), 'twofa_require_admins', SessionStore::SETTING]
        );
        $this->sessionBridge = new SessionBridge($this->database);
        $this->sessions = new SessionStore($this->sessionName(), $this->isHttps, $this->security[SessionStore::SETTING] ?? null);
        $cookie = $_COOKIE[$this->deviceCookieName()] ?? null;
        $this->deviceCookie = is_string($cookie) ? $cookie : null;

        $this->proofOfWork = new ProofOfWork(
            $this->database,
            $this->derivedKey('tryhackx-captcha-pow:v1'),
            ProofOfWork::clampMaxNumber($this->security['captcha_pow_max_number'] ?? null)
        );
        $this->captcha = new CaptchaGuard($this->security, $this->proofOfWork);
        $this->ladder = new StepUpGuard($this->database, $this->security);
        // A device counts only by a cookie this installation signed: as it arrives it is whatever the visitor typed.
        $visitor = StepUpGuard::subjects(null, $this->clientDigest, $this->accounts->deviceDigest($this->deviceCookie));
        $this->gate = new Gate($this->ladder, $this->captcha, $this->clientAddress, $this->clientDigest, $visitor);
        $this->twoFactor = new TwoFactor(
            $this->database,
            $this->derivedKey('tryhackx-totp-secret:v1'),
            $this->derivedKey('tryhackx-totp-recovery:v1')
        );
    }

    public function value(string $section, string $key): string
    {
        $value = $this->config[$section][$key] ?? null;
        if (!is_string($value) || $value === '') {
            throw new RuntimeException("Brak konfiguracji: {$section}.{$key}");
        }
        return $value;
    }

    public function baseUrl(): string
    {
        return (string) ($this->config['app']['base_url'] ?? '/');
    }

    public function sessionName(): string
    {
        return (string) ($this->config['session']['name'] ?? 'TRYHACKXSESSID');
    }

    /** Named after the session cookie, so two installations on one host keep theirs apart the same way. */
    public function deviceCookieName(): string
    {
        $name = $this->sessionName();
        return ((string) preg_replace('/SESSID$/D', '', $name) ?: $name) . 'DEVICE';
    }

    public function sessionPrint(): string
    {
        return SessionBridge::sessionFingerprint(session_id() ?: '');
    }

    public function mailer(): Mailer
    {
        return Mailer::fromConfig($this->config, $this->database ?? null);
    }

    public function transfers(): CatalogTransferGateway
    {
        return new CatalogTransferGateway($this->database, $this->value('transfer', 'key'), (string) ($this->config['transfer']['base_url'] ?? '/media-transfer'), $this->downloadRate());
    }

    /**
     * How fast this visitor may download: megabits of the settings as bytes a second. At home the way out of the house is
     * not used, so there is no limit.
     *
     * @return array{0:int,1:int}
     */
    private function downloadRate(): array
    {
        if (TrustedProxy::isAtHome($this->clientAddress)) {
            return [0, 0];
        }
        $settings = new AppSettings($this->database);
        return array_map(static fn (string $name): int => max(0, (int) $settings->storedSetting($name, '0')) * 125000, AppSettings::DOWNLOAD_SPEEDS);
    }

    public function service(): MediaService
    {
        return new MediaService((string) ($this->config['transfer']['internal_url'] ?? 'http://127.0.0.1:8765'), $this->value('transfer', 'key'));
    }

    public function alerts(): AccountAlerts
    {
        return new AccountAlerts($this->database, $this->mailer(), $this->twoFactor);
    }

    public function deviceLogins(): DeviceLogins
    {
        return new DeviceLogins($this->database, $this->derivedKey('tryhackx-device-login:v1'));
    }

    /** A panel left open for a minute must not be enough to take the server over for good. */
    public function requireConfirmed(Identity $identity): void
    {
        if ((int) ($_SESSION['confirmed_until'] ?? 0) < time()) {
            throw new BridgeConfirmationException('Podaj swoje hasło, aby to zrobić.', $this->twoFactor->isEnabled($identity->userId));
        }
    }

    public function mustHaveSecondFactor(bool $isOperator): bool
    {
        return $isOperator && ($this->security['twofa_require_admins'] ?? '0') === '1';
    }

    /** One key per purpose, made from the transfer key in a way that cannot be turned back. */
    private function derivedKey(string $purpose): string
    {
        return hash_hmac('sha256', $purpose, Encoding::fromBase64Url($this->value('transfer', 'key')), true);
    }

    private static function header(string $name): ?string
    {
        return is_string($_SERVER[$name] ?? null) ? $_SERVER[$name] : null;
    }
}
