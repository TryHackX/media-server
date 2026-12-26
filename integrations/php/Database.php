<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The one way into the database, so that it answers every part of the bridge alike. */
final class Database
{
    /** The same as in src/media_server/database.py. Left to the server, a word too long was cut on one machine and refused on another. */
    public const SQL_MODE = 'STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION';

    public static function open(string $dsn, string $user, string $password): PDO
    {
        $database = new PDO($dsn, $user, $password, [
            PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
            PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
            PDO::ATTR_EMULATE_PREPARES => false,
        ]);
        $database->exec("SET SESSION sql_mode = '" . self::SQL_MODE . "'");
        return $database;
    }
}
