<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** What chance puts on the start page: the same seed draws the same. */
final class RandomDraw
{
    /** A film, as opposed to a clip, a trailer or an extra from the disc. */
    public const FEATURE_MS = 2400000;
    /** A folder that reads as an album: enough tracks to be one, few enough not to be a dump. */
    private const ALBUM_MIN_TRACKS = 3;
    private const ALBUM_MAX_TRACKS = 80;
    /** A track, as opposed to a skit or a jingle; anything from LONG_FORM_MS up is a recording, not a track. */
    private const TRACK_MIN_MS = 60000;
    /** Drawn beyond what is shown, for what the remembered lists still name and the catalogue no longer has. */
    private const RANDOM_SPARE = 3;
    /** The most index probes one draw of tracks makes. */
    private const TRACK_PROBES = 200;
    /** Up to this many files, a music library's tracks are simply listed and drawn from evenly. */
    private const TRACK_LISTING = 2000;

    /** @var array{albums:list<int>,films:list<int>,series:array<int,array{0:int,1:int,2:int}>,tracks:array<int,int>}|null */
    private ?array $pools = null;

    /** @param array{music:bool,movies:bool} $access libraries the caller may open (Access::accessibleLibraries) */
    public function __construct(
        private readonly PDO $database,
        private readonly Identity $identity,
        private readonly array $access,
        private readonly HomeDismissals $declined,
        private readonly HomeCards $cards
    ) {
    }

    /**
     * What chance draws from: every folder that reads as an album, every film of feature length, every series with where
     * it begins and how long it is (`id => [first episode, episodes, seasons]`) — and, for tracks, only how many files
     * each source of the music library holds (the tracks themselves are found by probing, see randomTrackPicks()).
     *
     * @return array{albums:list<int>,films:list<int>,series:array<int,array{0:int,1:int,2:int}>,tracks:array<int,int>}
     */
    private function pools(): array
    {
        if ($this->pools !== null) {
            return $this->pools;
        }
        $pool = (new BridgeCache($this->database))->remembered('home:pools:v3', 300, function (): array {
            $albums = $this->database->query(
                "SELECT md.id
                   FROM media_directories md
                   INNER JOIN media_roots mr
                           ON mr.id = md.root_id AND mr.is_enabled = 1 AND mr.media_kind IN ('music', 'mixed')
                   INNER JOIN media_items mi
                           ON mi.root_id = md.root_id AND mi.directory_hash = md.path_hash
                          AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready' AND mi.media_kind = 'audio'
                  WHERE md.deleted_at IS NULL
                    AND md.parent_path_hash IS NOT NULL
                  GROUP BY md.id
                 HAVING COUNT(*) BETWEEN " . self::ALBUM_MIN_TRACKS . ' AND ' . self::ALBUM_MAX_TRACKS . '
                  ORDER BY md.id'
            )->fetchAll(PDO::FETCH_COLUMN);
            $films = [];
            $rows = $this->database->query(
                'SELECT mi.id, mi.relative_path
                   FROM media_items mi
                   INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                   LEFT JOIN media_title_lookups tl
                          ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash
                  WHERE ' . LibraryRules::filesSql('movies') . "
                    AND mi.deleted_at IS NULL
                    AND mi.catalog_status = 'ready'
                    AND mi.duration_ms >= " . self::FEATURE_MS . '
                    AND COALESCE(tl.is_episode, 0) = 0
                  ORDER BY mi.id'
            );
            foreach ($rows->fetchAll(PDO::FETCH_ASSOC) as $row) {
                // An episode the catalogue has not recognised as one still says so in its name.
                if (!HomeCards::namedEpisode((string) $row['relative_path'])) {
                    $films[] = (int) $row['id'];
                }
            }
            // A series is a work with at least one episode that can be played.
            $episodes = $this->database->query(
                "SELECT tl.id AS series_id, mi.id, mi.relative_path
                   FROM media_title_lookups tl
                   INNER JOIN media_roots mr
                           ON mr.id = tl.root_id AND mr.is_enabled = 1 AND mr.media_kind IN ('movies', 'mixed')
                   INNER JOIN media_items mi
                           ON mi.root_id = tl.root_id AND mi.title_subject_hash = tl.subject_hash
                          AND mi.media_kind = 'video' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                  WHERE tl.is_episode = 1
                  ORDER BY tl.id, mi.id"
            );
            $bySeries = [];
            foreach ($episodes->fetchAll(PDO::FETCH_ASSOC) as $row) {
                $bySeries[(int) $row['series_id']][] = $row;
            }
            $series = [];
            foreach ($bySeries as $id => $rows) {
                [$ordered, $seasons] = self::runningOrder($rows);
                $series[$id] = [(int) $ordered[0]['id'], count($ordered), $seasons];
            }
            // How many files each source of the music library holds, read off its top folder: the share of the track
            // probes each source gets.
            $tracks = [];
            $sources = $this->database->query(
                "SELECT md.root_id, md.descendant_file_count
                   FROM media_directories md
                   INNER JOIN media_roots mr
                           ON mr.id = md.root_id AND mr.is_enabled = 1 AND mr.media_kind IN ('music', 'mixed')
                  WHERE md.parent_path_hash IS NULL AND md.deleted_at IS NULL
                  ORDER BY md.root_id"
            );
            foreach ($sources->fetchAll(PDO::FETCH_ASSOC) as $row) {
                if ((int) $row['descendant_file_count'] > 0) {
                    $tracks[(int) $row['root_id']] = (int) $row['descendant_file_count'];
                }
            }
            return ['albums' => array_map('intval', $albums), 'films' => $films, 'series' => $series, 'tracks' => $tracks];
        });
        $series = [];
        foreach ((array) ($pool['series'] ?? []) as $id => $facts) {
            if (is_array($facts) && count($facts) === 3 && array_is_list($facts) && $facts === array_filter($facts, 'is_int')) {
                $series[(int) $id] = $facts;
            }
        }
        $tracks = [];
        foreach ((array) ($pool['tracks'] ?? []) as $sourceId => $count) {
            if (is_int($count) && $count > 0) {
                $tracks[(int) $sourceId] = $count;
            }
        }
        return $this->pools = [
            'albums' => array_values(array_filter((array) ($pool['albums'] ?? []), 'is_int')),
            'films' => array_values(array_filter((array) ($pool['films'] ?? []), 'is_int')),
            'series' => $series,
            'tracks' => $tracks,
        ];
    }

    /**
     * Films as the seed draws them: every film has the same chance.
     *
     * @return list<array<string, mixed>>
     */
    public function randomFilmPicks(int $limit, string $seed): array
    {
        $order = self::drawOrder($this->pools()['films'], $seed . '-films-', $this->declined->dismissedIds('item'));
        return array_map(
            static fn (int $id): array => ['id' => $id],
            array_slice($order, 0, $limit + 1 + self::RANDOM_SPARE)
        );
    }

    /**
     * Series as the seed draws them, each with the episode this account would start from.
     *
     * @return list<array<string, mixed>>
     */
    public function randomSeriesPicks(int $limit, string $seed): array
    {
        $known = $this->pools()['series'];
        $order = self::drawOrder(array_keys($known), $seed . '-series-', $this->declined->declinedSeries());
        $drawn = array_slice($order, 0, $limit + 1 + self::RANDOM_SPARE);
        if ($drawn === []) {
            return [];
        }
        $marks = implode(', ', array_fill(0, count($drawn), '?'));
        $works = $this->database->prepare(
            "SELECT tl.id, tl.root_id, tl.subject_hash, tl.status, tl.matched_title, tl.query_title,
                    tl.matched_year, tl.query_year
               FROM media_title_lookups tl
               INNER JOIN media_roots mr
                       ON mr.id = tl.root_id AND mr.is_enabled = 1 AND mr.media_kind IN ('movies', 'mixed')
              WHERE tl.is_episode = 1 AND tl.id IN ({$marks})"
        );
        $works->execute($drawn);
        $series = [];
        foreach ($works->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $series[(int) $row['id']] = $row + ['episodes' => []];
        }
        if ($series === []) {
            return [];
        }
        // A guest's playback is not recorded: every series starts at its beginning.
        $opened = $this->identity->isGuest ? [] : $this->openedAmong($series);
        if ($opened !== []) {
            $conditions = [];
            $bySubject = [];
            foreach ($opened as $id) {
                $bySubject[(int) $series[$id]['root_id'] . ':' . $series[$id]['subject_hash']] = $id;
                $conditions[] = '(mi.root_id = ? AND mi.title_subject_hash = ?)';
            }
            $episodes = $this->database->prepare(
                "SELECT mi.id, mi.root_id, mi.title_subject_hash, mi.relative_path, mi.duration_ms,
                        ps.play_count, ps.last_position_ms, ps.last_played_at
                   FROM media_items mi
                   LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = ?
                  WHERE mi.media_kind = 'video' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                    AND (" . implode(' OR ', $conditions) . ')'
            );
            $position = 1;
            $episodes->bindValue($position++, $this->identity->userId, PDO::PARAM_INT);
            foreach ($opened as $id) {
                $episodes->bindValue($position++, (int) $series[$id]['root_id'], PDO::PARAM_INT);
                $episodes->bindValue($position++, (string) $series[$id]['subject_hash'], PDO::PARAM_LOB);
            }
            $episodes->execute();
            foreach ($episodes->fetchAll(PDO::FETCH_ASSOC) as $row) {
                $id = $bySubject[(int) $row['root_id'] . ':' . $row['title_subject_hash']] ?? null;
                if ($id !== null) {
                    $series[$id]['episodes'][] = $row;
                }
            }
        }
        $picks = [];
        foreach ($drawn as $id) {
            if (!isset($series[$id])) {
                continue;
            }
            if ($series[$id]['episodes'] !== []) {
                $pick = self::seriesStart($series[$id]);
            } else {
                [$first, $episodeCount, $seasonCount] = $known[$id];
                $pick = [
                    'id' => $first,
                    'series' => self::seriesFacts($series[$id], $episodeCount, $seasonCount, 'first', null),
                ];
            }
            if ($pick !== null) {
                $picks[] = $pick;
            }
        }
        return $picks;
    }

    /**
     * Tracks as the seed draws them — without listing the tracks.
     *
     * @return list<array<string, mixed>>
     */
    public function randomTrackPicks(int $limit, string $seed): array
    {
        $sources = $this->pools()['tracks'];
        $total = array_sum($sources);
        if ($total < 1) {
            return [];
        }
        $declined = $this->declined->dismissedIds('item');
        $wanted = $limit + 1 + self::RANDOM_SPARE;
        if ($total <= self::TRACK_LISTING) {
            $marks = implode(', ', array_fill(0, count($sources), '?'));
            $listing = $this->database->prepare(
                "SELECT mi.id
                   FROM media_items mi
                  WHERE mi.root_id IN ({$marks})
                    AND mi.media_kind = 'audio' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                    AND mi.duration_ms >= " . self::TRACK_MIN_MS . ' AND mi.duration_ms < ' . LibraryRules::LONG_FORM_MS . '
                  ORDER BY mi.id'
            );
            $listing->execute(array_keys($sources));
            $order = self::drawOrder(
                array_map('intval', $listing->fetchAll(PDO::FETCH_COLUMN)),
                $seed . '-tracks-',
                $declined
            );
            return array_map(static fn (int $id): array => ['id' => $id], array_slice($order, 0, $wanted));
        }
        // A quarter more than is wanted: two points may fall into one gap and name the same track.
        $probes = min(self::TRACK_PROBES, $wanted + max(4, intdiv($wanted, 4)));
        $selects = [];
        $binds = [];
        for ($probe = 0; $probe < $probes; $probe++) {
            $share = unpack('N', md5($seed . '-source-' . $probe, true))[1] % $total;
            $sourceId = 0;
            foreach ($sources as $sourceId => $count) {
                if ($share < $count) {
                    break;
                }
                $share -= $count;
            }
            // The index is named: left to choose, the optimiser may prefer a plan
            // that sorts every track of the source to find the first one.
            $selects[] = "(SELECT {$probe} AS probe, mi.id
                             FROM media_items mi FORCE INDEX (uq_media_items_root_path)
                            WHERE mi.root_id = ? AND mi.path_hash >= ?
                              AND mi.media_kind = 'audio' AND mi.deleted_at IS NULL AND mi.catalog_status = 'ready'
                              AND mi.duration_ms >= " . self::TRACK_MIN_MS . ' AND mi.duration_ms < ' . LibraryRules::LONG_FORM_MS . '
                            ORDER BY mi.path_hash
                            LIMIT 1)';
            $binds[] = [(int) $sourceId, hash('sha256', $seed . '-track-' . $probe, true)];
        }
        $statement = $this->database->prepare(implode(' UNION ALL ', $selects));
        $position = 1;
        foreach ($binds as [$sourceId, $point]) {
            $statement->bindValue($position++, $sourceId, PDO::PARAM_INT);
            $statement->bindValue($position++, $point, PDO::PARAM_LOB);
        }
        $statement->execute();
        $found = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $found[(int) $row['probe']] = (int) $row['id'];
        }
        ksort($found);
        $picks = [];
        $taken = [];
        foreach ($found as $id) {
            if (isset($taken[$id]) || isset($declined[$id])) {
                continue;
            }
            $taken[$id] = true;
            $picks[] = ['id' => $id];
            if (count($picks) >= $wanted) {
                break;
            }
        }
        return $picks;
    }

    /**
     * "Zaskocz mnie": one album and one film, the same for the same seed.
     *
     * @return array{album?:array<string,mixed>,film?:array<string,mixed>}
     */
    public function surprisePicks(string $seed): array
    {
        $picks = [];
        $pool = $this->pools();
        if ($this->access['music']) {
            $order = self::drawOrder($pool['albums'], $seed . '-album-', $this->declined->dismissedIds('folder'));
            // The pool may be a few minutes old: the first few drawn are
            // checked against the catalogue as it is now.
            foreach (array_slice(array_chunk($order, 4), 0, 3) as $drawn) {
                $folders = [];
                foreach ($this->cards->folderFacts($drawn, 'music', true) as $folder) {
                    $folders[$folder['id']] = $folder;
                }
                foreach ($drawn as $id) {
                    $folder = $folders[$id] ?? null;
                    if ($folder !== null && $folder['first_item_id'] !== null
                        && $folder['item_count'] >= self::ALBUM_MIN_TRACKS
                        && $folder['item_count'] <= self::ALBUM_MAX_TRACKS) {
                        $picks['album'] = ['id' => $folder['first_item_id'], 'folder' => $folder];
                        break 2;
                    }
                }
            }
        }
        if ($this->access['movies']) {
            $order = self::drawOrder($pool['films'], $seed . '-film-', $this->declined->dismissedIds('item'));
            foreach (array_slice(array_chunk($order, 24), 0, 3) as $drawn) {
                $marks = implode(', ', array_fill(0, count($drawn), '?'));
                $open = $this->database->prepare(
                    "SELECT mi.id
                       FROM media_items mi
                       INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                       LEFT JOIN playback_stats ps ON ps.media_item_id = mi.id AND ps.user_id = ?
                      WHERE mi.id IN ({$marks})
                        AND mi.deleted_at IS NULL
                        AND mi.catalog_status = 'ready'
                        AND (ps.media_item_id IS NULL OR NOT (
                              (ps.play_count > 0 AND ps.last_position_ms = 0)
                              OR ps.last_position_ms > mi.duration_ms * " . LibraryRules::SEEN . '))'
                );
                $open->execute([$this->identity->userId, ...$drawn]);
                $unfinished = array_fill_keys(array_map('intval', $open->fetchAll(PDO::FETCH_COLUMN)), true);
                foreach ($drawn as $id) {
                    if (isset($unfinished[$id])) {
                        $picks['film'] = ['id' => $id];
                        break 2;
                    }
                }
            }
        }
        return $picks;
    }

    /**
     * Which of these series the account has opened an episode of.
     *
     * @param array<int, array<string, mixed>> $series rows of `media_title_lookups` by id
     * @return list<int> their ids
     */
    private function openedAmong(array $series): array
    {
        $bySubject = [];
        $conditions = [];
        foreach ($series as $id => $row) {
            $bySubject[(int) $row['root_id'] . ':' . $row['subject_hash']] = $id;
            $conditions[] = '(mi.root_id = ? AND mi.title_subject_hash = ?)';
        }
        $statement = $this->database->prepare(
            'SELECT mi.root_id, mi.title_subject_hash
               FROM media_items mi
               INNER JOIN playback_stats ps
                       ON ps.media_item_id = mi.id AND ps.user_id = ? AND ps.last_played_at IS NOT NULL
              WHERE ' . implode(' OR ', $conditions) . '
              GROUP BY mi.root_id, mi.title_subject_hash'
        );
        $position = 1;
        $statement->bindValue($position++, $this->identity->userId, PDO::PARAM_INT);
        foreach ($series as $row) {
            $statement->bindValue($position++, (int) $row['root_id'], PDO::PARAM_INT);
            $statement->bindValue($position++, (string) $row['subject_hash'], PDO::PARAM_LOB);
        }
        $statement->execute();
        $opened = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $id = $bySubject[(int) $row['root_id'] . ':' . $row['title_subject_hash']] ?? null;
            if ($id !== null) {
                $opened[] = $id;
            }
        }
        return $opened;
    }

    /**
     * One drawn series as a pick: its episode to start from, and what the card says about the whole.
     *
     * @param array<string, mixed> $series a row of `media_title_lookups` with its `episodes`
     * @return array<string, mixed>|null null for a series that has no playable episode left
     */
    private static function seriesStart(array $series): ?array
    {
        if ($series['episodes'] === []) {
            return null;
        }
        [$episodes, $seasonCount] = self::runningOrder($series['episodes']);
        // The furthest episode the account has opened, if any.
        $furthest = null;
        foreach ($episodes as $index => $episode) {
            if ($episode['last_played_at'] !== null) {
                $furthest = $index;
            }
        }
        $start = 'first';
        $chosen = 0;
        $resume = null;
        if ($furthest !== null) {
            $episode = $episodes[$furthest];
            $position = (int) ($episode['last_position_ms'] ?? 0);
            $duration = (int) ($episode['duration_ms'] ?? 0);
            // Finished as everywhere: reported complete (which zeroes the position) or left in the credits.
            $finished = ((int) ($episode['play_count'] ?? 0) > 0 && $position === 0)
                || ($duration > 0 && $position > $duration * LibraryRules::SEEN);
            if (!$finished) {
                [$start, $chosen, $resume] = ['resume', $furthest, $position];
            } elseif (($following = EpisodeOrder::after($episodes, $furthest)) !== null) {
                [$start, $chosen] = ['next', $following];
            } else {
                $start = 'again';
            }
        }
        return [
            'id' => (int) $episodes[$chosen]['id'],
            'series' => self::seriesFacts($series, count($episodes), $seasonCount, $start, $resume),
        ];
    }

    /**
     * Episodes in the order they are watched, and how many seasons their names speak of.
     *
     * @param list<array<string, mixed>> $episodes rows carrying `relative_path`
     * @return array{0:list<array<string, mixed>>,1:int}
     */
    public static function runningOrder(array $episodes): array
    {
        $seasons = [];
        foreach ($episodes as $index => $episode) {
            $parsed = EpisodeOrder::parse((string) $episode['relative_path']);
            $episodes[$index]['rank'] = $parsed === null ? PHP_INT_MAX : EpisodeOrder::rank($parsed);
            if ($parsed !== null && $parsed['season'] > 0) {
                $seasons[$parsed['season']] = true;
            }
        }
        usort($episodes, static fn (array $a, array $b): int => [$a['rank'], (string) $a['relative_path']]
            <=> [$b['rank'], (string) $b['relative_path']]);
        return [$episodes, count($seasons)];
    }

    /**
     * What a card says about the series as a whole.
     *
     * @param array<string, mixed> $series a row of `media_title_lookups`
     * @return array<string, mixed>
     */
    private static function seriesFacts(array $series, int $episodes, int $seasons, string $start, ?int $resume): array
    {
        $matched = $series['status'] === 'matched';
        $title = $matched && is_string($series['matched_title']) && $series['matched_title'] !== ''
            ? $series['matched_title']
            : (string) $series['query_title'];
        $year = $matched && $series['matched_year'] !== null ? $series['matched_year'] : $series['query_year'];
        return [
            'id' => (int) $series['id'],
            'title' => $title,
            'year' => $year === null ? null : (int) $year,
            'episode_count' => $episodes,
            'season_count' => $seasons,
            'start' => $start,
            'resume_ms' => $resume,
        ];
    }

    /**
     * The ids in the order a seed draws them, without the declined ones.
     *
     * @param list<int> $ids
     * @param array<int, true> $declined
     * @return list<int>
     */
    private static function drawOrder(array $ids, string $salt, array $declined): array
    {
        $weights = [];
        foreach ($ids as $id) {
            if (!isset($declined[$id])) {
                $weights[$id] = md5($salt . $id, true);
            }
        }
        asort($weights, SORT_STRING);
        return array_keys($weights);
    }
}
