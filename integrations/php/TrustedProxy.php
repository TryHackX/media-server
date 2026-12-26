<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/**
 * Who the request is really from, when something sits in front of us.
 *
 * Behind a reverse proxy `REMOTE_ADDR` is the proxy, so every visitor arrives
 * wearing the same address — and the two things that count by address, login
 * throttling and CAPTCHA, stop distinguishing anybody. The fix is not to trust
 * `X-Forwarded-For`: that header is written by the client and can say anything.
 * It is to trust it **only** when the peer that delivered it is one we named,
 * and then to walk it from the right, skipping hops that are also ours, until
 * the first address nobody vouches for. That one is the visitor.
 *
 * Trust is exact addresses, not ranges. One proxy in front of a home server is
 * one or two addresses, and range matching in both IP families is a lot of
 * arithmetic to get subtly wrong for a list that never grows.
 *
 * With no proxy configured — the default — this returns `REMOTE_ADDR` and the
 * header is never read at all.
 */
final class TrustedProxy
{
    /**
     * Parse the configured list: addresses separated by commas or whitespace.
     * The shared TOML parser rejects arrays on purpose, so a list is a string.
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

    /**
     * @param list<string> $trusted packed addresses from parseList()
     */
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
     * A proxy that terminates TLS speaks plain HTTP to the origin, so
     * `$_SERVER['HTTPS']` is unset here even though the visitor is on HTTPS.
     * Taken at face value that means two wrong answers at once: the bridge
     * rejects every request as insecure, and the session cookie loses its
     * `Secure` attribute — a cookie promised to HTTPS handed out over plain
     * HTTP. As with the address, the header counts only when the peer that
     * delivered it is one we named; otherwise the visitor could claim their
     * own plaintext connection is secure.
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
        // The last entry is the one our own peer wrote. Whatever stands to its
        // left came with the request: a proxy that appends rather than replaces
        // would pass on the visitor's own `X-Forwarded-Proto: https`, and
        // reading the first entry took a plain-HTTP visitor at their word. With
        // several proxies in a row, the one in front of us has to hand on what
        // it was told (replace, not append).
        $entries = preg_split('/\s*,\s*/', trim((string) $forwardedProto)) ?: [];
        $last = $entries === [] ? '' : (string) end($entries);

        return strtolower(trim($last)) === 'https';
    }

    /**
     * The address a limit is counted under.
     *
     * An IPv4 address is one line. An IPv6 *address* is not: a line is given a
     * /64 at the least and a client may pick a new address out of it for every
     * request, so limits kept per full address never bound an IPv6 visitor —
     * sign-in attempts, sign-ups (each mailing a chosen address) and the
     * pre-sign-in ladder alike. IPv6 is therefore counted by its /64, and an
     * IPv4 address written as IPv6 (`::ffff:192.0.2.1`) as that IPv4 address.
     * Anything that is not an address (a caller's own key) is returned as is.
     */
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
