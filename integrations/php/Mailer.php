<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOException;
use RuntimeException;

/** Delivers account mail over SMTP, or writes it to a spool directory when no mail server is configured. */
final class Mailer
{
    public const SECURITY = ['starttls', 'tls', 'none'];
    public const SPOOL_DAYS = 14;
    /** app_settings: why the last letter did not go out; gone once one does. */
    public const FAILURE_SETTING = 'mail_last_failure';
    private const TIMEOUT_SECONDS = 12;

    /** @param array<string, mixed> $mail */
    public function __construct(private readonly array $mail, private readonly ?PDO $database = null)
    {
    }

    /** @param array<string, array<string, mixed>> $config */
    public static function fromConfig(array $config, ?PDO $database = null): self
    {
        return new self(is_array($config['mail'] ?? null) ? $config['mail'] : [], $database);
    }

    public function usesSpool(): bool
    {
        return !is_string($this->mail['host'] ?? null) || $this->mail['host'] === '';
    }

    public function send(string $recipient, string $subject, string $body): void
    {
        if (filter_var($recipient, FILTER_VALIDATE_EMAIL) === false) {
            throw new RuntimeException('Nieprawidłowy adres odbiorcy.');
        }
        $message = $this->compose($recipient, $subject, $body);
        if ($this->usesSpool()) {
            $this->spool($recipient, $message);
            return;
        }
        try {
            $this->transmit($recipient, $message);
        } catch (RuntimeException $failure) {
            $this->noteFailure($failure->getMessage());
            throw $failure;
        }
        $this->noteFailure(null);
    }

    /** @return list<array{text:string,detail:string,at:string}> why the last letter did not go out, for the panel */
    public function failures(): array
    {
        if ($this->database === null || $this->usesSpool()) {
            return [];
        }
        $statement = $this->database->prepare('SELECT setting_value AS detail, updated_at AS at FROM app_settings WHERE setting_key = ?');
        $statement->execute([self::FAILURE_SETTING]);
        return array_map(static fn (array $row): array => ['text' => 'Ostatni list z serwera nie wyszedł'] + $row, $statement->fetchAll(PDO::FETCH_ASSOC));
    }

    /** For the panel: whoever signs up is told nothing of a letter that did not go out. */
    private function noteFailure(?string $reason): void
    {
        try {
            if ($reason === null) {
                $this->database?->prepare('DELETE FROM app_settings WHERE setting_key = ?')->execute([self::FAILURE_SETTING]);
                return;
            }
            $this->database?->prepare(
                'INSERT INTO app_settings (setting_key, setting_value) VALUES (?, ?)
                 ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value), updated_at = CURRENT_TIMESTAMP(6)'
            )->execute([self::FAILURE_SETTING, mb_substr(mb_scrub($reason), 0, 500)]);
        } catch (PDOException) {
        }
    }

    private function compose(string $recipient, string $subject, string $body): string
    {
        $fromAddress = (string) ($this->mail['from_address'] ?? 'no-reply@localhost');
        $fromName = (string) ($this->mail['from_name'] ?? 'TryHackX Media');
        // Encoded so non-ASCII subjects survive; the body goes out as UTF-8 text.
        $encodedSubject = '=?UTF-8?B?' . base64_encode($subject) . '?=';
        $encodedName = '=?UTF-8?B?' . base64_encode($fromName) . '?=';
        $headers = [
            "From: {$encodedName} <{$fromAddress}>",
            "To: <{$recipient}>",
            "Subject: {$encodedSubject}",
            'MIME-Version: 1.0',
            'Content-Type: text/plain; charset=UTF-8',
            'Content-Transfer-Encoding: 8bit',
            'Date: ' . date(DATE_RFC2822),
            'Message-ID: <' . bin2hex(random_bytes(16)) . '@' . self::messageIdDomain($fromAddress) . '>',
        ];
        return implode("\r\n", $headers) . "\r\n\r\n" . str_replace("\n", "\r\n", $body) . "\r\n";
    }

    /** The right-hand side of Message-ID: the domain the message is from. */
    private static function messageIdDomain(string $fromAddress): string
    {
        $domain = strtolower((string) substr((string) strrchr($fromAddress, '@'), 1));
        return preg_match('/\A[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?\z/D', $domain) === 1 ? $domain : 'localhost';
    }

    private function spool(string $recipient, string $message): void
    {
        $directory = (string) ($this->mail['spool_path'] ?? '');
        if ($directory === '') {
            throw new RuntimeException('Brak katalogu na wiadomości.');
        }
        // Silenced on purpose: each failure below is an exception with its own
        // message, and PHP's warning beside it only adds a second line to the log.
        if (!is_dir($directory) && !@mkdir($directory, 0770, true) && !is_dir($directory)) {
            throw new RuntimeException('Nie można utworzyć katalogu wiadomości.');
        }
        // Whole messages, with addresses and links that open an account, are not kept for ever.
        $keptFor = max(1, (int) ($this->mail['spool_days'] ?? self::SPOOL_DAYS)) * 86400;
        foreach (glob(rtrim($directory, '/\\') . '/*.eml') ?: [] as $file) {
            if (time() - (int) @filemtime($file) > $keptFor) {
                @unlink($file);
            }
        }
        $safeRecipient = self::fileRecipient($recipient);
        // The name carried a timestamp to the second and the address, so two messages to the same person inside one
        // second overwrote each other and one simply vanished.
        $path = sprintf(
            '%s/%s-%s-%s.eml',
            rtrim($directory, '/\\'),
            date('Ymd-His'),
            $safeRecipient,
            bin2hex(random_bytes(3))
        );
        if (@file_put_contents($path, $message, LOCK_EX) === false) {
            throw new RuntimeException('Nie można zapisać wiadomości.');
        }
    }

    private static function fileRecipient(string $recipient): string
    {
        return preg_replace('/[^A-Za-z0-9._@-]/', '_', $recipient) ?? 'odbiorca';
    }

    /** Messages kept on disk for somebody whose account is gone. */
    public function forget(string $recipient): void
    {
        $directory = rtrim((string) ($this->mail['spool_path'] ?? ''), '/\\');
        foreach ($directory === '' ? [] : (glob($directory . '/*.eml') ?: []) as $file) {
            if (preg_match('/^\d{8}-\d{6}-' . preg_quote(self::fileRecipient($recipient), '/') . '-[0-9a-f]{6}\.eml$/iD', basename($file)) === 1) {
                @unlink($file);
            }
        }
    }

    private function transmit(string $recipient, string $message): void
    {
        $host = (string) $this->mail['host'];
        $port = (int) ($this->mail['port'] ?? 587);
        $security = strtolower((string) ($this->mail['security'] ?? 'starttls'));
        if (!in_array($security, self::SECURITY, true)) {
            throw new RuntimeException("Nieznana wartość mail.security: {$security}. Przy porcie 587 wpisz starttls, przy 465 tls.");
        }
        $endpoint = $security === 'tls' ? "ssl://{$host}:{$port}" : "tcp://{$host}:{$port}";

        $socket = @stream_socket_client($endpoint, $errorCode, $errorMessage, self::TIMEOUT_SECONDS);
        if ($socket === false) {
            throw new RuntimeException("Nie można połączyć się z serwerem poczty: {$errorMessage}");
        }
        stream_set_timeout($socket, self::TIMEOUT_SECONDS);
        try {
            $this->expect($socket, 220);
            $this->command($socket, 'EHLO ' . $this->heloName(), 250);
            if ($security === 'starttls') {
                $this->command($socket, 'STARTTLS', 220);
                if (!stream_socket_enable_crypto($socket, true, STREAM_CRYPTO_METHOD_TLS_CLIENT)) {
                    throw new RuntimeException('Nie można zestawić szyfrowania STARTTLS.');
                }
                // The server advertises a different feature set once encrypted.
                $this->command($socket, 'EHLO ' . $this->heloName(), 250);
            }
            $username = $this->mail['username'] ?? null;
            $password = $this->mail['password'] ?? null;
            if (is_string($username) && $username !== '' && is_string($password)) {
                $this->command($socket, 'AUTH LOGIN', 334);
                $this->command($socket, base64_encode($username), 334);
                $this->command($socket, base64_encode($password), 235);
            }
            $this->command($socket, 'MAIL FROM:<' . (string) $this->mail['from_address'] . '>', 250);
            $this->command($socket, "RCPT TO:<{$recipient}>", [250, 251]);
            $this->command($socket, 'DATA', 354);
            // A lone dot would end the message early, so escape it per RFC 5321.
            $escaped = preg_replace('/^\./m', '..', $message) ?? $message;
            fwrite($socket, $escaped . "\r\n.\r\n");
            $this->expect($socket, 250);
            // The mail server has the letter from here on, whatever it says to the farewell.
            try {
                $this->command($socket, 'QUIT', [221, 250]);
            } catch (RuntimeException) {
            }
        } finally {
            fclose($socket);
        }
    }

    private function heloName(): string
    {
        // `[mail] helo_name`, or the host of `[app] base_url`; the config loader validates both.
        $configured = $this->mail['helo_name'] ?? null;
        if (is_string($configured) && $configured !== '') {
            return $configured;
        }
        $host = (string) ($_SERVER['SERVER_NAME'] ?? 'localhost');
        return preg_match('/^[A-Za-z0-9.-]+$/D', $host) === 1 ? $host : 'localhost';
    }

    /** @param resource $socket @param int|array<int, int> $expected */
    private function command($socket, string $line, int|array $expected): void
    {
        fwrite($socket, $line . "\r\n");
        $this->expect($socket, $expected);
    }

    /** @param resource $socket @param int|array<int, int> $expected */
    private function expect($socket, int|array $expected): void
    {
        $codes = is_array($expected) ? $expected : [$expected];
        $reply = '';
        while (($line = fgets($socket, 1024)) !== false) {
            $reply .= $line;
            // Continuation lines carry a dash after the code; the last one a space.
            if (strlen($line) >= 4 && $line[3] === ' ') {
                break;
            }
        }
        if ($reply === '') {
            throw new RuntimeException('Serwer poczty nie odpowiada. Przy porcie 465 mail.security to tls, przy 587 starttls.');
        }
        $code = (int) substr(trim($reply), 0, 3);
        if (!in_array($code, $codes, true)) {
            throw new RuntimeException('Serwer poczty odrzucił polecenie: ' . trim($reply));
        }
    }
}
