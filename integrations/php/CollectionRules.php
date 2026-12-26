<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** The rules of a smart list: read from a request, kept as JSON, turned into SQL. */
final class CollectionRules
{
    /** @return array<string, mixed>|null */
    public static function collectionRules(mixed $value): ?array
    {
        if ($value === null) {
            return null;
        }
        if (!is_array($value) || array_is_list($value)) {
            throw new BridgeRequestException('Nieprawidłowe reguły playlisty.');
        }
        $rules = [
            'query' => Input::optionalText($value['query'] ?? null, 191),
            'favorite' => Input::enumValue($value['favorite'] ?? 'any', ['any', 'yes', 'no']),
            'rating_status' => Input::enumValue($value['rating_status'] ?? 'all', ['all', 'rated', 'unrated']),
            'play_scope' => Input::enumValue($value['play_scope'] ?? 'total', ['own', 'total', 'others', 'unplayed']),
            'date_scope' => Input::enumValue($value['date_scope'] ?? 'any', ['any', 'own', 'total', 'others']),
            'played_from' => Input::optionalDate($value['played_from'] ?? null),
            'played_to' => Input::optionalDate($value['played_to'] ?? null),
            'rating_scope' => Input::enumValue($value['rating_scope'] ?? 'community', ['own', 'community', 'both']),
            'min_plays' => Input::boundedNumber($value['min_plays'] ?? 0, 0, 1000000000, true),
            'max_plays' => Input::boundedNumber($value['max_plays'] ?? 0, 0, 1000000000, true),
            'min_user_rating' => Input::boundedNumber($value['min_user_rating'] ?? 0, 0, 5, false),
            'max_user_rating' => Input::boundedNumber($value['max_user_rating'] ?? 0, 0, 5, false),
            'min_rating' => Input::boundedNumber($value['min_rating'] ?? 0, 0, 5, false),
            'max_rating' => Input::boundedNumber($value['max_rating'] ?? 0, 0, 5, false),
            'min_rating_count' => Input::boundedNumber($value['min_rating_count'] ?? 0, 0, 1000000000, true),
            'max_rating_count' => Input::boundedNumber($value['max_rating_count'] ?? 0, 0, 1000000000, true),
            // 0 means "no bound" here, exactly as it does for plays and ratings,
            // so a list can ask for "before 1980" without inventing a floor.
            'min_year' => Input::boundedNumber($value['min_year'] ?? 0, 0, 2049, true),
            'max_year' => Input::boundedNumber($value['max_year'] ?? 0, 0, 2049, true),
            'genres' => self::genreIdList($value['genres'] ?? null),
        ];
        if (($rules['max_plays'] > 0 && $rules['min_plays'] > $rules['max_plays'])
            || ($rules['max_user_rating'] > 0 && $rules['min_user_rating'] > $rules['max_user_rating'])
            || ($rules['max_rating'] > 0 && $rules['min_rating'] > $rules['max_rating'])
            || ($rules['max_rating_count'] > 0 && $rules['min_rating_count'] > $rules['max_rating_count'])
            || ($rules['max_year'] > 0 && $rules['min_year'] > $rules['max_year'])
            || ($rules['played_from'] !== null && $rules['played_to'] !== null
                && $rules['played_from'] > $rules['played_to'])) {
            throw new BridgeRequestException('Minimalna wartość nie może przekraczać maksymalnej.');
        }
        return $rules;
    }

    /**
     * Genre identifiers a rule selects, cleaned to a short list of positive ints.
     *
     * @return list<int>
     */
    public static function genreIdList(mixed $value): array
    {
        if (!is_array($value)) {
            return [];
        }
        $ids = [];
        foreach ($value as $entry) {
            $id = (int) (is_scalar($entry) ? $entry : 0);
            if ($id > 0 && !in_array($id, $ids, true)) {
                $ids[] = $id;
            }
            if (count($ids) >= 30) {
                break;
            }
        }
        return $ids;
    }

    /** @param array<string, mixed> $rules
     * @return array{0:string,1:array<string, int|float|string>}
     */
    public static function collectionRuleSql(array $rules): array
    {
        $conditions = [];
        $params = [];
        $query = is_string($rules['query'] ?? null) ? trim($rules['query']) : '';
        if ($query !== '') {
            [$conditions[], $params] = LibrarySearch::searchRule($query);
        }
        // "Mine" in a rule is its author's: `rur` and `rps` are the author's ratings and plays, whoever reads the
        // list, and `opa` and `ups` are other people's.
        if (($rules['favorite'] ?? 'any') === 'yes') {
            $conditions[] = 'rur.favorite = 1';
        } elseif (($rules['favorite'] ?? 'any') === 'no') {
            $conditions[] = 'COALESCE(rur.favorite, 0) = 0';
        }
        if (($rules['rating_status'] ?? 'all') === 'rated') {
            $conditions[] = 'rur.rating IS NOT NULL';
        } elseif (($rules['rating_status'] ?? 'all') === 'unrated') {
            $conditions[] = 'rur.rating IS NULL';
        }
        $playScope = $rules['play_scope'] ?? 'total';
        $playColumn = match ($playScope) {
            'own', 'unplayed' => 'COALESCE(rps.play_count, 0)',
            'others' => 'GREATEST(COALESCE(mpt.play_count, 0) - COALESCE(rps.play_count, 0) - COALESCE(ups.play_count, 0), 0)',
            default => 'COALESCE(mpt.play_count, 0)',
        };
        if ($playScope === 'unplayed') {
            $conditions[] = 'COALESCE(rps.play_count, 0) = 0';
        }
        // A range that excludes nothing ("from 0, no upper limit") is not written at all.
        $minPlays = (int) ($rules['min_plays'] ?? 0);
        $maxPlays = Input::unboundedMaximum($rules['max_plays'] ?? 0, 1000000000);
        if ($minPlays > 0 || $maxPlays < 1000000000) {
            $barePlays = match ($playScope) {
                'own', 'unplayed' => 'rps.play_count',
                'others' => null,
                default => 'mpt.play_count',
            };
            $conditions[] = ($minPlays > 0 && $barePlays !== null ? $barePlays : $playColumn)
                . ' BETWEEN :rule_min_plays AND :rule_max_plays';
            $params['rule_min_plays'] = $minPlays;
            $params['rule_max_plays'] = $maxPlays;
        }
        $ratingScope = $rules['rating_scope'] ?? 'community';
        if (in_array($ratingScope, ['own', 'both'], true)) {
            $minOwn = (float) ($rules['min_user_rating'] ?? 0);
            $maxOwn = Input::unboundedMaximum($rules['max_user_rating'] ?? 0, 5);
            if ($minOwn > 0 || $maxOwn < 5) {
                $conditions[] = ($minOwn > 0 ? 'rur.rating' : 'COALESCE(rur.rating, 0)')
                    . ' BETWEEN :rule_min_user_rating AND :rule_max_user_rating';
                $params['rule_min_user_rating'] = $minOwn;
                $params['rule_max_user_rating'] = $maxOwn;
            }
        }
        if (in_array($ratingScope, ['community', 'both'], true)) {
            $minAverage = (float) ($rules['min_rating'] ?? 0);
            $maxAverage = Input::unboundedMaximum($rules['max_rating'] ?? 0, 5);
            if ($minAverage > 0 || $maxAverage < 5) {
                $conditions[] = ($minAverage > 0 ? 'ra.avg_rating' : 'COALESCE(ra.avg_rating, 0)')
                    . ' BETWEEN :rule_min_rating AND :rule_max_rating';
                $params['rule_min_rating'] = $minAverage;
                $params['rule_max_rating'] = $maxAverage;
            }
        }
        $minRatingCount = (int) ($rules['min_rating_count'] ?? 0);
        $maxRatingCount = Input::unboundedMaximum($rules['max_rating_count'] ?? 0, 1000000000);
        if ($minRatingCount > 0 || $maxRatingCount < 1000000000) {
            $conditions[] = ($minRatingCount > 0 ? 'ra.rating_count' : 'COALESCE(ra.rating_count, 0)')
                . ' BETWEEN :rule_min_rating_count AND :rule_max_rating_count';
            $params['rule_min_rating_count'] = $minRatingCount;
            $params['rule_max_rating_count'] = $maxRatingCount;
        }
        $dateScope = $rules['date_scope'] ?? 'any';
        $dateColumn = match ($dateScope) {
            'own' => 'rps.last_played_at',
            'total' => 'mpt.last_played_at',
            'others' => 'opa.last_played_at',
            default => null,
        };
        if ($dateColumn !== null && is_string($rules['played_from'] ?? null)) {
            $conditions[] = "{$dateColumn} >= :rule_played_from";
            $params['rule_played_from'] = $rules['played_from'] . ' 00:00:00';
        }
        if ($dateColumn !== null && is_string($rules['played_to'] ?? null)) {
            $conditions[] = "{$dateColumn} < DATE_ADD(:rule_played_to, INTERVAL 1 DAY)";
            $params['rule_played_to'] = $rules['played_to'] . ' 00:00:00';
        }
        // A release year and a genre are known for films, and only for those a lookup has reached; a file with
        // neither must drop out of a list that asks for them rather than sneak in on a COALESCE to zero, which is why
        // these read the column directly instead of defaulting it.
        $minYear = (int) ($rules['min_year'] ?? 0);
        $maxYear = (int) ($rules['max_year'] ?? 0);
        if ($minYear > 0) {
            $conditions[] = 'mi.release_year >= :rule_min_year';
            $params['rule_min_year'] = $minYear;
        }
        if ($maxYear > 0) {
            $conditions[] = 'mi.release_year <= :rule_max_year';
            $params['rule_max_year'] = $maxYear;
        }
        $genres = is_array($rules['genres'] ?? null) ? $rules['genres'] : [];
        if ($genres !== []) {
            // Any of them, not all: "sci-fi or fantasy" is what a person means by ticking two boxes, and "sci-fi and
            // fantasy" collects almost nothing on a real library.
            $placeholders = [];
            foreach (array_values($genres) as $index => $genreId) {
                $name = 'rule_genre_' . $index;
                $placeholders[] = ':' . $name;
                $params[$name] = (int) $genreId;
            }
            $conditions[] = 'EXISTS (SELECT 1 FROM media_item_genres mig'
                . ' WHERE mig.media_item_id = mi.id AND mig.genre_id IN (' . implode(', ', $placeholders) . '))';
        }
        return [$conditions === [] ? '' : ' AND ' . implode(' AND ', $conditions), $params];
    }

    /**
     * The rules of a smart list as stored, or null for a hand-made one.
     *
     * @param array<string, mixed> $collection
     * @return array<string, mixed>|null
     */
    public static function storedRules(array $collection): ?array
    {
        if (($collection['rules_json'] ?? null) === null) {
            return null;
        }
        $rules = json_decode((string) $collection['rules_json'], true, 32, JSON_THROW_ON_ERROR);
        return is_array($rules) ? $rules : null;
    }

    /** Whose rating a playlist's queue shows. */
    public static function queueRatingMode(mixed $value): string
    {
        return $value === null
            ? 'inherit'
            : Input::enumValue($value, ['inherit', 'owner', 'viewer', 'average', 'none']);
    }

    /** Whose favourite marks a playlist's queue shows; see queueRatingMode. */
    public static function queueFavoriteMode(mixed $value): string
    {
        return $value === null
            ? 'inherit'
            : Input::enumValue($value, ['inherit', 'owner', 'viewer', 'none']);
    }
}
