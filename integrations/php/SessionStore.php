<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use RuntimeException;

/** Whether a session is still good is said by `user_sessions`, not by its file (LegacySessionBridge::trackSession). */
final class SessionStore
{
    public const SETTING = 'session_idle_days';
    public const DEFAULT_DAYS = 14;
    public const MAXIMUM_DAYS = 90;

    /** 0 for a cookie that goes with the browser. */
    private const COOKIE_KEY = 'media_cookie_sent_at';
    private const COOKIE_RENEWAL_SECONDS = 86400;
    private const ANONYMOUS_SECONDS = 86400;

    public readonly int $idleSeconds;

    public function __construct(private readonly string $name, private readonly bool $secure, mixed $idleDays)
    {
        $this->idleSeconds = self::days($idleDays) * 86400;
    }

    public static function days(mixed $setting): int
    {
        $days = filter_var($setting, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1, 'max_range' => self::MAXIMUM_DAYS]]);
        return is_int($days) ? $days : self::DEFAULT_DAYS;
    }

    public function open(string $folder): void
    {
        ini_set('session.use_only_cookies', '1');
        ini_set('session.use_strict_mode', '1');
        ini_set('session.gc_maxlifetime', (string) $this->idleSeconds);
        session_name($this->name);
        session_set_cookie_params(['lifetime' => 0] + $this->cookieOptions());
        // PHP's own limiter would forbid keeping even a cover.
        session_cache_limiter('');

        $usual = (string) session_save_path();
        if (is_dir($folder) || @mkdir($folder, 0700, true) || is_dir($folder)) {
            session_save_path($folder);
            ini_set('session.gc_probability', '1');
            ini_set('session.gc_divisor', '100');
            if (@session_start()) {
                if ($_SESSION === [] && random_int(1, 50) === 1) {
                    self::forgetVisits($folder);
                }
                return;
            }
            session_save_path($usual);
        }
        if (!isset($_COOKIE[$this->name])) {
            error_log("TryHackX bridge: cannot write to {$folder}, so sessions stay in PHP's own folder and end when PHP cleans it");
        }
        if (!session_start()) {
            throw new RuntimeException('Nie można uruchomić sesji.');
        }
    }

    /** @param array<string, mixed> $session */
    public function keep(array &$session, bool $untilClosed): void
    {
        // PHP has just sent one of its own, which goes with the browser.
        header_remove('Set-Cookie');
        $session[self::COOKIE_KEY] = $untilClosed ? 0 : time();
        $this->sendCookie($untilClosed ? 0 : time() + $this->idleSeconds);
    }

    /** @param array<string, mixed> $session */
    public function renew(array &$session): void
    {
        $sentAt = $session[self::COOKIE_KEY] ?? 0;
        if (!is_int($sentAt) || $sentAt === 0 || time() - $sentAt < self::COOKIE_RENEWAL_SECONDS) {
            return;
        }
        $session[self::COOKIE_KEY] = time();
        $this->sendCookie(time() + $this->idleSeconds);
    }

    public function end(): void
    {
        $_SESSION = [];
        setcookie($this->name, '', ['expires' => time() - 42000] + $this->cookieOptions());
        if (!session_destroy()) {
            throw new RuntimeException('Nie można zakończyć sesji.');
        }
    }

    private function sendCookie(int $expires): void
    {
        setcookie($this->name, (string) session_id(), ['expires' => $expires] + $this->cookieOptions());
    }

    /** @return array{path: string, secure: bool, httponly: true, samesite: 'Strict'} */
    private function cookieOptions(): array
    {
        return ['path' => '/', 'secure' => $this->secure, 'httponly' => true, 'samesite' => 'Strict'];
    }

    private static function forgetVisits(string $folder): void
    {
        foreach (glob($folder . '/sess_*') ?: [] as $file) {
            if (time() - (int) @filemtime($file) > self::ANONYMOUS_SECONDS
                && !str_contains((string) @file_get_contents($file), 'logged_in')) {
                @unlink($file);
            }
        }
    }
}
