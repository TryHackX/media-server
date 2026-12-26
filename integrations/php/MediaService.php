<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use CurlHandle;
use RuntimeException;

/** The media service on this machine: the jobs an administrator hands to it. */
final class MediaService
{
    private readonly string $address;
    private readonly string $key;

    /** @param string $transferKey The key the grants are sealed with. The header carries another one, made from it, so whoever sees the header cannot forge a grant. */
    public function __construct(string $address, string $transferKey)
    {
        $this->address = rtrim($address, '/');
        // Must match internal_api_key() in the service (routes_jobs.py).
        $this->key = hash('sha256', 'tryhackx-internal-api:' . Encoding::fromBase64Url($transferKey));
    }

    /**
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function post(string $path, array $payload): array
    {
        $handle = $this->reach($path);
        curl_setopt_array($handle, [
            CURLOPT_POST => true,
            CURLOPT_TIMEOUT => 8,
            CURLOPT_HTTPHEADER => ['Content-Type: application/json', 'X-Media-Internal-Key: ' . $this->key],
            CURLOPT_POSTFIELDS => json_encode((object) $payload, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES),
        ]);
        $response = curl_exec($handle);
        if (!is_string($response)) {
            error_log('TryHackX bridge: the media service does not answer: ' . curl_error($handle));
            throw new BridgeUnavailableException('Usługa serwera multimediów nie odpowiada. Sprawdź, czy jest uruchomiona.');
        }
        $status = (int) curl_getinfo($handle, CURLINFO_RESPONSE_CODE);
        if (($status < 200 || $status >= 300) && $status !== 409) {
            throw new RuntimeException('Usługa indeksowania odrzuciła zlecenie: ' . $status);
        }
        $decoded = json_decode($response, true, 16, JSON_THROW_ON_ERROR);
        if (!is_array($decoded) || array_is_list($decoded)) {
            throw new RuntimeException('Usługa indeksowania zwróciła nieprawidłową odpowiedź.');
        }
        return $decoded;
    }

    public function isAlive(): bool
    {
        $handle = $this->reach('/health/live');
        curl_setopt($handle, CURLOPT_TIMEOUT, 4);
        return is_string(curl_exec($handle)) && curl_getinfo($handle, CURLINFO_RESPONSE_CODE) === 200;
    }

    private function reach(string $path): CurlHandle
    {
        if (preg_match('#^http://(?:127\.0\.0\.1|\[::1\]|localhost):[0-9]{1,5}$#D', $this->address) !== 1) {
            throw new RuntimeException('Wewnętrzny adres usługi musi wskazywać loopback.');
        }
        if (!function_exists('curl_init')) {
            throw new RuntimeException('Rozszerzenie PHP cURL jest wymagane do połączenia z usługą serwera multimediów.');
        }
        $handle = curl_init($this->address . $path);
        if ($handle === false) {
            throw new RuntimeException('Nie można uruchomić połączenia z usługą serwera multimediów.');
        }
        curl_setopt_array($handle, [CURLOPT_RETURNTRANSFER => true, CURLOPT_CONNECTTIMEOUT => 2]);
        return $handle;
    }
}
