<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/**
 * Who the request is really from, when something sits in front of us. The list of addresses is read from the right, for as
 * long as our own proxies wrote it: what stands further left anybody can send.
 */
final class TrustedProxy
{
    /**
     * Parse the configured list: addresses separated by commas or whitespace.
     *
     * @return list<string> normalised addresses, invalid entries dropped
     */
    public static function parseList(mixed $configured): array
    {
        return array_values(array_unique(array_filter(array_map(self::single(...), self::entries($configured)), 'is_string')));
    }

    /** @return list<string> the entries that name no single address: with one of them everybody behind that proxy counts as one visitor */
    public static function unreadable(mixed $configured): array
    {
        return array_values(array_filter(self::entries($configured), static fn (string $entry): bool => self::single($entry) === null));
    }

    /** Whether the address is of a home network, or of this computer: such addresses are not used on the Internet. */
    public static function isAtHome(string $address): bool
    {
        $packed = self::normalise($address);
        $plain = $packed === null ? false : inet_ntop($packed);
        return $plain !== false && filter_var($plain, FILTER_VALIDATE_IP, FILTER_FLAG_NO_PRIV_RANGE | FILTER_FLAG_NO_RES_RANGE) === false;
    }

    /** @param list<string> $trusted packed addresses from parseList() */
    public static function isTrusted(string $remoteAddress, array $trusted): bool
    {
        $peer = self::normalise($remoteAddress);
        return $peer !== null && in_array($peer, $trusted, true);
    }

    /** @return list<string> */
    private static function entries(mixed $configured): array
    {
        return is_string($configured) ? preg_split('/[\s,]+/', $configured, -1, PREG_SPLIT_NO_EMPTY) ?: [] : [];
    }

    /** An address written as a range of one (203.0.113.10/32) is that address. */
    private static function single(string $entry): ?string
    {
        return self::normalise((string) preg_replace(str_contains($entry, ':') ? '#/128$#' : '#/32$#', '', $entry));
    }

    /** @param list<string> $trusted packed addresses from parseList() */
    public static function clientAddress(string $remoteAddress, ?string $forwardedFor, array $trusted): string
    {
        if (!self::isTrusted($remoteAddress, $trusted)) {
            // The request did not come through a proxy we know, so whatever the
            // header says about earlier hops is the client's own claim.
            return $remoteAddress;
        }

        $hops = preg_split('/\s*,\s*/', trim((string) $forwardedFor)) ?: [];
        for ($index = count($hops) - 1; $index >= 0; $index--) {
            $packed = self::normalise($hops[$index]);
            if ($packed === null) {
                // A hop we cannot read means the chain stops being evidence;
                // everything to its left could have been invented.
                break;
            }
            if (!in_array($packed, $trusted, true)) {
                return self::present($hops[$index]);
            }
        }

        return $remoteAddress;
    }

    /**
     * Was the request HTTPS before it reached us?
     *
     * @param list<string> $trusted packed addresses from parseList()
     */
    public static function isHttps(
        string $remoteAddress,
        bool $directlyHttps,
        ?string $forwardedProto,
        array $trusted
    ): bool {
        if ($directlyHttps) {
            return true;
        }
        if (!self::isTrusted($remoteAddress, $trusted)) {
            return false;
        }
        // The last entry is the one our own peer wrote.
        $entries = preg_split('/\s*,\s*/', trim((string) $forwardedProto)) ?: [];
        $last = $entries === [] ? '' : (string) end($entries);

        return strtolower(trim($last)) === 'https';
    }

    /** The address a limit is counted under: an IPv6 one by its /64, for one home has as many others as it likes. */
    public static function limitKey(string $address): string
    {
        $packed = self::normalise($address);
        if ($packed === null) {
            return $address;
        }
        if (strlen($packed) === 4) {
            return (string) inet_ntop($packed);
        }
        if (str_starts_with($packed, str_repeat("\0", 10) . "\xff\xff")) {
            return (string) inet_ntop(substr($packed, 12));
        }
        return inet_ntop(substr($packed, 0, 8) . str_repeat("\0", 8)) . '/64';
    }

    /** Packed form, so ::1 and 0:0:0:0:0:0:0:1 are the same address. */
    private static function normalise(string $address): ?string
    {
        $cleaned = self::present($address);
        if ($cleaned === '') {
            return null;
        }
        $packed = @inet_pton($cleaned);

        return $packed === false ? null : $packed;
    }

    /** Strip what proxies add around an address: spaces, quotes, [brackets]. */
    private static function present(string $address): string
    {
        $cleaned = trim($address, " \t\n\r\0\x0B\"'");
        if (str_starts_with($cleaned, '[')) {
            $end = strpos($cleaned, ']');
            if ($end !== false) {
                return substr($cleaned, 1, $end - 1);
            }
        }

        return $cleaned;
    }
}
