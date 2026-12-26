<?php

declare(strict_types=1);

use TryHackX\Media\Integration\Bridge;
use TryHackX\Media\Integration\Response;

// Before anything of the program is loaded: the files may be only half replaced.
$updateMarker = dirname(__DIR__, 3) . '/config/installer.update.json';
if (is_file($updateMarker) && (json_decode((string) @file_get_contents($updateMarker), true)['site_open'] ?? false) !== true) {
    http_response_code(503);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store, max-age=0');
    header('Retry-After: 60');
    echo '{"error":"updating","message":"Trwa aktualizacja serwera. Spróbuj za kilka minut."}';
    exit;
}

require __DIR__ . '/../autoload.php';

Response::begin();
(new Bridge())->answer();
