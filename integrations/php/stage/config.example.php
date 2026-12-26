<?php

declare(strict_types=1);

// Skopiuj poza publiczny DocumentRoot i ustaw TRYHACKX_BRIDGE_CONFIG na pełną ścieżkę kopii.
return [
    'database' => [
        'dsn' => 'mysql:host=127.0.0.1;port=3306;dbname=media_server_stage;charset=utf8mb4',
        'user' => 'media_server_stage',
        'password' => 'CHANGE_ME',
    ],
    'transfer' => [
        'key' => 'BASE64URL_32_BYTE_KEY',
        'base_url' => '/media-transfer',
        // Wyłącznie zaufany adres loopback używany przez PHP do zlecania skanów.
        'internal_url' => 'http://127.0.0.1:8765',
    ],
    'session' => [
        // Własne ciasteczko, nie współdzielone `PHPSESSID`. Zmieniaj tylko wtedy,
        // gdy na tym hoście coś innego używa tej samej nazwy; same litery i cyfry.
        'name' => 'TRYHACKXSESSID',
        // Wyłączyć wyłącznie w sieci prywatnej bez TLS (patrz docs/PUBLIC-EXPOSURE.md,
        // „Home network”). Przy dostępie z internetu HTTPS jest obowiązkowe: bez niego
        // hasło i ciasteczko sesji lecą tekstem.
        'require_https' => true,
    ],
    // Bez 'mail.host' wiadomości aktywacyjne trafiają do logs/mail/ jako pliki .eml.
    // 'security': 'starttls' przy porcie 587, 'tls' przy 465, 'none' tylko w sieci domowej.
    // 'mail' => [
    //     'host' => 'smtp.example.com',
    //     'port' => 587,
    //     'security' => 'starttls',
    //     'username' => 'noreply@example.com',
    //     'password' => 'CHANGE_ME',
    //     'from_address' => 'noreply@example.com',
    //     'from_name' => 'TryHackX Media',
    //     // Nazwa w EHLO; domyślnie host z 'app.base_url'.
    //     'helo_name' => 'media.example.com',
    //     // Folder na wiadomości, gdy nie ma 'host'; domyślnie logs/mail.
    //     'spool_path' => '/var/lib/tryhackx-media-server/mail',
    // ],
    // Adres własnego reverse proxy (VPS), któremu wolno powiedzieć, kto jest gościem.
    // Bez niego wszyscy goście za tym proxy liczą się jako jeden adres.
    // 'proxy' => ['trusted' => '203.0.113.10'],
    // Publiczny adres aplikacji. Domyślnie '/', czyli katalog główny serwera.
    // Przy wystawieniu publicznym **musi** to być pełny adres — link aktywacyjny
    // idzie e-mailem, a w ścieżce względnej nikt nie kliknie.
    // 'app' => ['base_url' => 'https://media.example.org/'],
];
