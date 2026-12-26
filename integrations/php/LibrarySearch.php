<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use PDOStatement;

/** What a search finds: the words of a query, what they are looked for in, and which folders it goes through. */
final class LibrarySearch
{
    /** How many words of a query are looked for one by one; the rest of a longer one is looked for as it stands. */
    private const SEARCH_WORDS = 8;
    /**
     * What a search does not hear: the marks a letter is written with where they stand apart from it, as a Mac writes
     * file names ("o" and an acute accent).
     */
    private const COMBINING_MARKS = [
        "\u{0300}", "\u{0301}", "\u{0302}", "\u{0303}", "\u{0307}", "\u{0308}", "\u{030A}", "\u{030B}", "\u{030C}", "\u{0327}", "\u{0328}",
    ];

    public static function cleanQuery(string $query): string
    {
        $query = trim($query);
        if (preg_match('//u', $query) !== 1 || mb_strlen($query, 'UTF-8') > 191 || preg_match('/[\x00-\x1F\x7F]/u', $query) === 1) {
            throw new BridgeRequestException();
        }
        return $query;
    }

    /** @return list<string> the words of a text, without case, marks written apart and the separators file names use for spaces */
    public static function words(string $text): array
    {
        $folded = (string) preg_replace('/\p{Mn}+/u', '', mb_strtolower($text, 'UTF-8'));
        return preg_split('/\s+/u', str_replace(['_', '-', '.', '/', 'ł'], [' ', ' ', ' ', ' ', 'l'], $folded), -1, PREG_SPLIT_NO_EMPTY) ?: [];
    }

    /**
     * The words of a query, folded as the text they are looked for in.
     *
     * @return array<int, string>
     */
    private static function searchWords(string $query): array
    {
        $words = self::words($query);
        return count($words) <= self::SEARCH_WORDS
            ? $words
            : [...array_slice($words, 0, self::SEARCH_WORDS - 1), implode(' ', array_slice($words, self::SEARCH_WORDS - 1))];
    }

    /** Fold the separators that file names use into plain spaces. */
    private static function searchable(string $expression): string
    {
        $folded = "LOWER({$expression})";
        foreach (['_', '-', '.', '/'] as $separator) {
            $folded = "REPLACE({$folded}, '{$separator}', ' ')";
        }
        foreach (self::COMBINING_MARKS as $mark) {
            $folded = "REPLACE({$folded}, '{$mark}', '')";
        }
        // The collation takes "ó" for "o" and "ż" for "z", and "ł" for a letter of its own.
        return "REPLACE({$folded}, 'ł', 'l')";
    }

    /** Every word of the query, in any order. A query of separators alone finds everything. */
    private static function searchCondition(string $haystack, string $query): string
    {
        $words = array_map(
            static fn (int $place): string => "{$haystack} LIKE :search_word_{$place} ESCAPE '\\\\'",
            array_keys(self::searchWords($query))
        );
        return $words === [] ? 'TRUE' : '(' . implode(' AND ', $words) . ')';
    }

    /** Everything a media row can be found by: name, folder path and tags. */
    public static function itemSearchCondition(string $query): string
    {
        return self::searchCondition("CONCAT_WS(' ', mi.search_text, mo.search_text)", $query);
    }

    public static function directorySearchCondition(string $query): string
    {
        return self::searchCondition(self::searchable('md.relative_path'), $query);
    }

    /** @return array<string, string> what a search condition binds */
    private static function searchValues(string $query): array
    {
        $values = [];
        foreach (self::searchWords($query) as $place => $word) {
            $values["search_word_{$place}"] = '%' . self::escapeLike($word) . '%';
        }
        return $values;
    }

    public static function bindSearch(PDOStatement $statement, string $query): void
    {
        foreach (self::searchValues($query) as $name => $value) {
            $statement->bindValue(":{$name}", $value, PDO::PARAM_STR);
        }
    }

    /**
     * The files a search for these words finds, as a condition and what it binds: a smart list collects the same.
     *
     * @return array{0:string,1:array<string, string>} the statement has to join `media_metadata_overrides mo`
     */
    public static function searchRule(string $query): array
    {
        return [self::itemSearchCondition($query), self::searchValues($query)];
    }

    /** The files of a folder and of everything below it, as one index range. */
    public static function subtreeSql(string $alias = 'mi', string $suffix = ''): string
    {
        return "({$alias}.relative_path LIKE :path_prefix{$suffix} ESCAPE '\\\\'"
            . " AND {$alias}.relative_path COLLATE utf8mb4_bin LIKE :path_exact{$suffix} ESCAPE '\\\\')";
    }

    public static function bindSubtree(PDOStatement $statement, string $relativePath, string $suffix = ''): void
    {
        $pattern = $relativePath === '' ? '%' : self::escapeLike($relativePath) . '/%';
        $statement->bindValue(":path_prefix{$suffix}", $pattern, PDO::PARAM_STR);
        $statement->bindValue(":path_exact{$suffix}", $pattern, PDO::PARAM_STR);
    }

    private static function escapeLike(string $value): string
    {
        return str_replace(['\\', '%', '_'], ['\\\\', '\\%', '\\_'], $value);
    }

    /**
     * The WHERE that selects the files a listing is about.
     *
     * @param array<string, string|int> $filters
     * @return array{0:string,1:bool} condition and whether the subtree is in scope
     */
    public static function itemScopeSql(string $query, array $filters): array
    {
        $subtree = $query !== '' || $filters !== [];
        $where = $subtree ? self::subtreeSql() : 'mi.directory_hash = :directory_hash';
        if ($query !== '') {
            $where .= ' AND ' . self::itemSearchCondition($query);
        }
        foreach (LibraryFilters::filterConditions($filters) as $condition) {
            $where .= ' AND ' . $condition;
        }
        return [$where, $subtree];
    }

    /**
     * What {@see itemScopeSql()} asked for: the subtree, or the folder's own files.
     *
     * @param array<string, mixed> $directory
     */
    public static function bindItemScope(PDOStatement $statement, array $directory, bool $subtree): void
    {
        if ($subtree) {
            self::bindSubtree($statement, (string) $directory['relative_path']);
            return;
        }
        $statement->bindValue(':directory_hash', (string) $directory['path_hash'], PDO::PARAM_LOB);
    }
}
