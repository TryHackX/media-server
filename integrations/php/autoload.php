<?php

declare(strict_types=1);

// Each class of the bridge has a file of its own name, but the refusals, which share one.
spl_autoload_register(static function (string $class): void {
    if (str_starts_with($class, 'TryHackX\\Media\\Integration\\')) {
        $file = __DIR__ . '/' . basename(strtr($class, '\\', '/')) . '.php';
        require_once is_file($file) ? $file : __DIR__ . '/BridgeException.php';
    }
});
