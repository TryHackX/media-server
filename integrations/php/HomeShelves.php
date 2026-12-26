<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The start page: what to carry on with, what is new, and what might be worth an evening. */
final class HomeShelves
{
    public const SHELVES = [
        'continue_movies', 'continue_music', 'next_episodes', 'recent_movies', 'recent_music',
        'recommended_movies', 'recommended_music', 'popular',
        'random_films', 'random_series', 'random_tracks',
    ];
    /** The shelves that are a draw: they carry the seed they were drawn with. */
    public const RANDOM_SHELVES = ['random_films', 'random_series', 'random_tracks'];
    public const DEFAULT_LIMIT = 12;
    public const MAX_LIMIT = 24;
    public const MAX_SHELF_LIMIT = 60;
    private const RECENT_COUNT_DAYS = 30;

    private readonly string $daySeed;
    private readonly HomeDismissals $declined;
    private readonly HomePicks $suggested;
    private readonly RandomDraw $draw;
    private readonly HomeCards $cards;

    /** @param array{music:bool,movies:bool} $access libraries the caller may open (Access::accessibleLibraries) */
    public function __construct(private readonly PDO $database, private readonly Identity $identity, private readonly array $access)
    {
        // Suggestions keep still for a day: going back to the start page must not reshuffle it, and tomorrow may offer
        // something else.
        $this->daySeed = hash('crc32b', $identity->userId . '|' . gmdate('Y-m-d'));
        $this->declined = new HomeDismissals($database, $identity, $access);
        $this->cards = new HomeCards($database, $identity);
        $this->suggested = new HomePicks($database, $identity, $access, $this->daySeed, $this->declined, $this->cards);
        $this->draw = new RandomDraw($database, $identity, $access, $this->declined, $this->cards);
    }

    /**
     * The whole page, one shelf of it, or a re-rolled "surprise".
     *
     * @return array<string, mixed>
     */
    public function page(int $limit, ?string $shelf, ?string $seed): array
    {
        $ceiling = $shelf === null ? self::MAX_LIMIT : self::MAX_SHELF_LIMIT;
        if ($limit < 1 || $limit > $ceiling) {
            throw new BridgeRequestException();
        }
        if ($shelf !== null && $shelf !== 'surprise' && !in_array($shelf, self::SHELVES, true)) {
            throw new BridgeRequestException();
        }
        if ($seed !== null && preg_match('/\A[A-Za-z0-9_-]{8,64}\z/D', $seed) !== 1) {
            throw new BridgeRequestException();
        }
        $home = [
            'generated_at' => BridgeTime::now(),
            'can_dismiss' => !$this->identity->isGuest,
            'dismissed_count' => $this->declined->dismissedCount(),
        ];
        $wanted = match ($shelf) {
            null => self::SHELVES,
            'surprise' => [],
            default => [$shelf],
        };
        // One seed for everything that is drawn: the page's own, or the account's for the day.
        $drawSeed = $seed ?? 'day-' . $this->daySeed;
        $picks = $this->picks($wanted, $limit, $drawSeed);
        $surprise = $shelf === null || $shelf === 'surprise' ? $this->draw->surprisePicks($drawSeed) : null;

        // Every file of every shelf, read once.
        $ids = [];
        foreach ($picks as $shelfPicks) {
            foreach ($shelfPicks as $pick) {
                $ids[$pick['id']] = true;
            }
        }
        foreach (['album', 'film'] as $slot) {
            if (isset($surprise[$slot])) {
                $ids[$surprise[$slot]['id']] = true;
            }
        }
        $cards = $this->cards->cards(array_keys($ids));

        if ($shelf !== 'surprise') {
            $shelves = [];
            foreach ($wanted as $name) {
                $built = [];
                foreach ($picks[$name] as $pick) {
                    $card = HomeCards::card($pick, $cards);
                    if ($card !== null) {
                        $built[] = $card;
                    }
                }
                $shelves[$name] = ['cards' => array_slice($built, 0, $limit), 'has_more' => count($built) > $limit]
                    + (in_array($name, self::RANDOM_SHELVES, true) ? ['seed' => $drawSeed] : []);
            }
            $home['shelves'] = $shelves;
            if ($shelf === null) {
                $home['libraries'] = $this->libraries();
                $home['hero'] = self::hero($shelves);
            }
        }
        if ($surprise !== null) {
            $home['surprise'] = [
                'seed' => $drawSeed,
                'album' => isset($surprise['album']) ? HomeCards::card($surprise['album'], $cards) : null,
                'film' => isset($surprise['film']) ? HomeCards::card($surprise['film'], $cards) : null,
            ];
        }
        return $home;
    }

    /**
     * What goes on each wanted shelf, as picks (`id` and the shelf's own facts).
     *
     * @param list<string> $wanted
     * @return array<string, list<array<string, mixed>>>
     */
    private function picks(array $wanted, int $limit, string $drawSeed): array
    {
        $guest = $this->identity->isGuest;
        $picks = array_fill_keys($wanted, []);
        $want = static fn (string $name): bool => in_array($name, $wanted, true);
        // A guest's playback is not recorded, so there is nothing to continue,
        // nothing to learn from and nobody to compare with.
        if (!$guest) {
            if ($want('continue_movies') && $this->access['movies']) {
                $picks['continue_movies'] = $this->suggested->continuePicks('movies', $limit);
            }
            if ($want('continue_music') && $this->access['music']) {
                $picks['continue_music'] = $this->suggested->continuePicks('music', $limit);
            }
            if ($want('next_episodes') && $this->access['movies']) {
                $picks['next_episodes'] = (new NextUp($this->database))->nextEpisodePicks(
                    $this->identity,
                    $limit,
                    $this->declined->dismissedIds('item'),
                    $this->daySeed
                );
            }
        }
        if ($want('recent_movies') && $this->access['movies']) {
            $picks['recent_movies'] = $this->suggested->recentMoviePicks($limit);
        }
        if ($want('recent_music') && $this->access['music']) {
            $picks['recent_music'] = $this->suggested->recentMusicPicks($limit);
        }
        if (!$guest) {
            // What is already waiting above is not suggested again below.
            $shown = [];
            foreach (['continue_movies', 'continue_music', 'next_episodes'] as $earlier) {
                foreach ($picks[$earlier] ?? [] as $pick) {
                    $shown[$pick['id']] = true;
                }
            }
            if ($want('recommended_movies') && $this->access['movies']) {
                $picks['recommended_movies'] = $this->suggested->recommendedMoviePicks($limit, $shown);
            }
            if ($want('recommended_music') && $this->access['music']) {
                $picks['recommended_music'] = $this->suggested->recommendedMusicPicks($limit, $shown);
            }
            if ($want('popular')) {
                $picks['popular'] = $this->suggested->popularPicks($limit);
            }
        }
        // Chance is nobody's history, so a guest account gets these too.
        if ($want('random_films') && $this->access['movies']) {
            $picks['random_films'] = $this->draw->randomFilmPicks($limit, $drawSeed);
        }
        if ($want('random_series') && $this->access['movies']) {
            $picks['random_series'] = $this->draw->randomSeriesPicks($limit, $drawSeed);
        }
        if ($want('random_tracks') && $this->access['music']) {
            $picks['random_tracks'] = $this->draw->randomTrackPicks($limit, $drawSeed);
        }
        return $picks;
    }

    /**
     * How much each library the account may open holds — for the tiles drawn when there is nothing to continue.
     *
     * @return list<array<string, mixed>>
     */
    private function libraries(): array
    {
        $counted = (new BridgeCache($this->database))->remembered('home:libraries:v1', 300, function (): array {
            $counts = [];
            foreach (['music', 'movies'] as $library) {
                $statement = $this->database->prepare(
                    'SELECT COUNT(*) AS item_count,
                            COUNT(DISTINCT mi.root_id, mi.directory_hash) AS folder_count,
                            SUM(mi.created_at > DATE_SUB(CURRENT_TIMESTAMP(6), INTERVAL ' . self::RECENT_COUNT_DAYS . ' DAY)) AS recent_count,
                            SUM(COALESCE(tl.is_episode, 0) = 1) AS episode_count,
                            COUNT(DISTINCT CASE WHEN tl.is_episode = 1 THEN tl.id END) AS series_count
                       FROM media_items mi
                       INNER JOIN media_roots mr ON mr.id = mi.root_id AND mr.is_enabled = 1
                       LEFT JOIN media_title_lookups tl
                              ON tl.root_id = mi.root_id AND tl.subject_hash = mi.title_subject_hash
                      WHERE ' . LibraryRules::filesSql($library) . "
                        AND mi.deleted_at IS NULL
                        AND mi.catalog_status = 'ready'"
                );
                $statement->execute();
                $row = $statement->fetch(PDO::FETCH_ASSOC) ?: [];
                $items = (int) ($row['item_count'] ?? 0);
                $episodes = $library === 'movies' ? (int) ($row['episode_count'] ?? 0) : 0;
                $counts[$library] = [
                    'kind' => $library,
                    'item_count' => $items,
                    'folder_count' => (int) ($row['folder_count'] ?? 0),
                    'film_count' => $library === 'movies' ? $items - $episodes : 0,
                    'series_count' => $library === 'movies' ? (int) ($row['series_count'] ?? 0) : 0,
                    'episode_count' => $episodes,
                    'recent_count' => (int) ($row['recent_count'] ?? 0),
                ];
            }
            return $counts;
        });
        $libraries = [];
        foreach (['music', 'movies'] as $library) {
            if ($this->access[$library] && is_array($counted[$library] ?? null)) {
                $libraries[] = $counted[$library];
            }
        }
        return $libraries;
    }

    /**
     * The most recent unfinished film or long recording: the page's headline.
     *
     * @param array<string, array{cards:list<array<string,mixed>>,has_more:bool}> $shelves
     * @return array<string, mixed>|null
     */
    private static function hero(array $shelves): ?array
    {
        $hero = null;
        $candidates = $shelves['continue_movies']['cards'] ?? [];
        foreach ($shelves['continue_music']['cards'] ?? [] as $card) {
            if (($card['long_form'] ?? false) === true) {
                $candidates[] = $card;
            }
        }
        foreach ($candidates as $card) {
            // Both are UTC in one spelling, so the later instant is the later string.
            if ($hero === null || strcmp((string) $card['last_played_at'], (string) $hero['last_played_at']) > 0) {
                $hero = $card;
            }
        }
        return $hero;
    }
}
