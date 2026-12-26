<?php

declare(strict_types=1);

/** The letters of the schedule: what has been wrong with the server for a day, and the weekly digest of the library. */

use TryHackX\Media\Integration\BridgeConfigLoader;
use TryHackX\Media\Integration\Database;
use TryHackX\Media\Integration\LibraryDigest;
use TryHackX\Media\Integration\Mailer;
use TryHackX\Media\Integration\MediaService;
use TryHackX\Media\Integration\ServerHealth;

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

require __DIR__ . '/../autoload.php';

$configPath = getenv('TRYHACKX_BRIDGE_CONFIG');
if (!is_string($configPath) || $configPath === '') {
    $fallback = dirname(__DIR__, 3) . '/config/config.local.toml';
    $configPath = is_file($fallback) ? $fallback : '';
}
if ($configPath === '') {
    fwrite(STDERR, "Brak konfiguracji: ustaw TRYHACKX_BRIDGE_CONFIG.\n");
    exit(2);
}

$config = BridgeConfigLoader::load($configPath);
$database = Database::open(
    (string) $config['database']['dsn'],
    (string) $config['database']['user'],
    (string) $config['database']['password']
);

$digest = new LibraryDigest(
    $database,
    Mailer::fromConfig($config, $database),
    (string) ($config['app']['base_url'] ?? '/')
);

$base = rtrim((string) ($config['app']['base_url'] ?? '/'), '/');
$service = new MediaService((string) ($config['transfer']['internal_url'] ?? 'http://127.0.0.1:8765'), (string) $config['transfer']['key']);
$health = (new ServerHealth($database, $service, Mailer::fromConfig($config, $database), $config))->tell($base . '/admin/');
if ($health['told'] !== [] || $health['over'] !== []) {
    printf("Stan serwera: do naprawy: %s; już działa: %s\n", implode(', ', $health['told']) ?: '-', implode(', ', $health['over']) ?: '-');
}

$force = in_array('--force', $argv ?? [], true);
$result = $digest->run($force);
printf(
    "Wysłano: %d, nie udało się: %d, pominięto (za wcześnie): %d, bez nowości: %d%s\n",
    $result['sent'],
    $result['failed'],
    $result['skipped'],
    $result['empty'],
    $result['spooled'] ? ' — wiadomości zapisane w ' . $config['mail']['spool_path'] : ''
);
// A run in which a message could not be sent is a failed run: the timer's unit (and whoever reads its status) must
// see it.
if ($result['failed'] > 0) {
    fwrite(STDERR, 'Nie wysłano do: ' . implode(', ', $result['failed_recipients']) . "\n");
    exit(1);
}
exit(0);
