<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOException;

/** What leaves the bridge: JSON that nobody keeps, a picture, a file to save. */
final class Response
{
    /** The connection the times of an answer are converted through, once there is one. */
    private static ?PDO $clock = null;

    public static function begin(): void
    {
        ini_set('display_errors', '0');
        // "X-Powered-By: PHP/8.x" tells a stranger which advisories to read first.
        header_remove('X-Powered-By');
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store, max-age=0');
        header('Pragma: no-cache');
        header('X-Content-Type-Options: nosniff');
        header('X-Frame-Options: DENY');
        header("Content-Security-Policy: default-src 'none'; frame-ancestors 'none'");
        header('Referrer-Policy: no-referrer');
    }

    public static function clock(PDO $database): void
    {
        self::$clock = $database;
    }

    /** @param array<string, mixed> $payload */
    public static function json(int $status, array $payload): never
    {
        http_response_code($status);
        if (self::$clock !== null) {
            try {
                $payload = BridgeTime::withIso(self::$clock, $payload);
            } catch (PDOException $error) {
                // The answer is worth more than its second spelling of the time.
                error_log('tryhackx-bridge iso timestamps skipped: ' . $error->getMessage());
            }
        }
        echo json_encode($payload, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
        exit;
    }

    /** A cover kept in the database: a file's own, a playlist's. */
    public static function image(string $mimeType, string $bytes): never
    {
        // Under an address with its own mark in it (`artwork_revision`) a picture is that picture for good; under any
        // other it may be another one tomorrow, so the browser asks.
        $mark = strtoupper(substr(hash('sha256', $bytes), 0, 16));
        header('Cache-Control: ' . (($_GET['revision'] ?? null) === $mark ? 'private, max-age=31536000, immutable' : 'private, no-cache'));
        header('ETag: "' . $mark . '"');
        header_remove('Pragma');
        if (($_SERVER['HTTP_IF_NONE_MATCH'] ?? '') === '"' . $mark . '"') {
            http_response_code(304);
            exit;
        }
        header('Content-Type: ' . $mimeType);
        header('Content-Length: ' . strlen($bytes));
        echo $bytes;
        exit;
    }

    /** @param array{mime_type:string,filename:string,body:string} $file */
    public static function download(array $file): never
    {
        $ascii = preg_replace('/[^A-Za-z0-9 ._-]/', '_', $file['filename']) ?? 'export';
        header('Content-Type: ' . $file['mime_type']);
        header('Content-Length: ' . strlen($file['body']));
        header('Content-Disposition: attachment; filename="' . $ascii . '"; filename*=UTF-8\'\'' . rawurlencode($file['filename']));
        header('Cache-Control: private, no-store');
        echo $file['body'];
        exit;
    }

    /** @param int $seconds For how long the browser may go to the same place without asking again. */
    public static function redirect(string $address, int $seconds): never
    {
        header('Cache-Control: private, max-age=' . $seconds);
        header_remove('Pragma');
        header('Location: ' . $address, true, 302);
        exit;
    }
}
