<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use InvalidArgumentException;

/** Bytes as text that is safe in an address, a header and a cookie. */
final class Encoding
{
    public static function base64Url(string $bytes): string
    {
        return rtrim(strtr(base64_encode($bytes), '+/', '-_'), '=');
    }

    public static function fromBase64Url(string $text): string
    {
        $bytes = base64_decode(strtr($text, '-_', '+/') . str_repeat('=', (4 - strlen($text) % 4) % 4), true);
        if ($bytes === false) {
            throw new InvalidArgumentException('Niepoprawny klucz base64url.');
        }
        return $bytes;
    }
}
