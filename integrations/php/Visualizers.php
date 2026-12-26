<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The visualizers the server knows, and the presets an account starred in them. */
final class Visualizers
{
    /** Every visualiser the server knows, in running order. */
    public const VISUALIZER_IDS = [
        // Internal: the player's own visualizations as presets of one plugin.
        'internal',
        // "Ulubione": the account's favourite presets of every visualizer, played in turn.
        'favorites',
        // MilkDrop through butterchurn (WebGL 2 + WebAssembly); the second one plays only the presets Ryan Geiss
        // made.
        'milkdrop', 'geiss',
        // Geiss (Winamp): Ryan Geiss's Geiss 4.30 plug-in ported from its BSD source, its 25 maps
        // as presets. The id is the one of "Geiss Classic", the look-alike it replaced.
        'geiss-classic',
        // Winamp AVS through vendored webvs; offered only by builds with presets.
        'avs',
        // VoltViz: voltviz's own visualizations (vendored, three.js / WebGPU) as
        // presets. New to every install, so it arrives enabled.
        'voltviz',
        // Formy dźwięku: the project's own 3D visualizations (plain WebGL 2) as presets.
        'soundforms',
        // Shadery: Monkey Hi Hat's and music_visualizer's shaders (WebGL 2) as presets; offered only by builds with
        // them in frontend/vendor.
        'shaders',
        // Klasyka retro: the Atari Video Music (a simulation of its circuit), tracker screens and, in builds with the
        // port in frontend/vendor/cthugha, Cthugha-L — as presets.
        'retro',
    ];
    /** Visualizers tried and taken out again before they were ever committed (Party Mode, Snow Globe). */
    private const REMOVED_VISUALIZERS = ['party-mode', 'snowglobe'];
    /** The player's own visualizations, each a plugin of its own until Internal took them over (08.11.2026). */
    private const FORMER_INTERNAL_VISUALIZERS = [
        'snow-spectrum', 'poweramp', 'solar-flare', 'flow-field', 'warp-tunnel', 'kaleidoscope',
        'ring-warp', 'orbit-analyzer', 'glitch-spectrum', 'prism-tunnel', 'chromatic-cathedral',
        'quantum-ribbon', 'milkdrop-pulse', 'neon-metropolis', 'particle-spectrum', 'vortex',
    ];
    /** How many presets one account may star in one visualizer. */
    private const VISUALIZER_FAVORITES_LIMIT = 500;

    public function __construct(private readonly PDO $database)
    {
    }

    /**
     * The account's favourite visualizer presets, by visualizer, in the order they were starred.
     *
     * @return array{stored: bool, favorites: array<string, list<array{id: string, label: string}>>|object}
     */
    public function visualizerFavorites(Identity $identity): array
    {
        if ($identity->isGuest) {
            return ['stored' => false, 'favorites' => (object) []];
        }
        return ['stored' => true, 'favorites' => $this->favoritePresetsOf($identity->userId, null) ?: (object) []];
    }

    /**
     * Star or unstar presets of one visualizer: `visualizer_id` and `presets`, a list of `{id, label, favorite}` — one
     * when the star is clicked, the browser's whole list the first time the account sees it.
     *
     * @param array<string, mixed> $payload
     * @return array{success: true, favorites: list<array{id: string, label: string}>}
     */
    public function saveVisualizerFavorites(Identity $identity, array $payload): array
    {
        if ($identity->isGuest) {
            throw new BridgeAuthorizationException('Ulubione wizualizacji należą do konta.');
        }
        $visualizerId = $payload['visualizer_id'] ?? null;
        // "Ulubione" lists the favourites of the others; it has none of its own.
        if (!is_string($visualizerId) || !in_array($visualizerId, self::VISUALIZER_IDS, true) || $visualizerId === 'favorites') {
            throw new BridgeRequestException();
        }
        $presets = $payload['presets'] ?? null;
        if (!is_array($presets) || !array_is_list($presets) || $presets === []
            || count($presets) > self::VISUALIZER_FAVORITES_LIMIT) {
            throw new BridgeRequestException();
        }
        $changes = [];
        foreach ($presets as $preset) {
            if (!is_array($preset) || !is_bool($preset['favorite'] ?? null)) {
                throw new BridgeRequestException();
            }
            $changes[] = [
                'id' => self::presetText($preset['id'] ?? null, false),
                'label' => self::presetText($preset['label'] ?? '', true),
                'favorite' => $preset['favorite'],
            ];
        }
        $this->database->beginTransaction();
        try {
            // A label that comes empty (a browser that never knew it) leaves the stored one.
            $star = $this->database->prepare(
                "INSERT INTO visualizer_favorites (user_id, visualizer_id, preset_id, preset_label)
                 VALUES (:user_id, :visualizer_id, :preset_id, :preset_label)
                 ON DUPLICATE KEY UPDATE preset_label = IF(VALUES(preset_label) = '', preset_label, VALUES(preset_label))"
            );
            $unstar = $this->database->prepare(
                'DELETE FROM visualizer_favorites
                  WHERE user_id = :user_id AND visualizer_id = :visualizer_id AND preset_id = :preset_id'
            );
            foreach ($changes as $change) {
                $key = ['user_id' => $identity->userId, 'visualizer_id' => $visualizerId, 'preset_id' => $change['id']];
                if ($change['favorite']) {
                    $star->execute($key + ['preset_label' => $change['label']]);
                } else {
                    $unstar->execute($key);
                }
            }
            $count = $this->database->prepare(
                'SELECT COUNT(*) FROM visualizer_favorites WHERE user_id = :user_id AND visualizer_id = :visualizer_id'
            );
            $count->execute(['user_id' => $identity->userId, 'visualizer_id' => $visualizerId]);
            if ((int) $count->fetchColumn() > self::VISUALIZER_FAVORITES_LIMIT) {
                throw new BridgeRequestException(sprintf(
                    'W jednej wizualizacji może być najwyżej %d ulubionych.',
                    self::VISUALIZER_FAVORITES_LIMIT
                ));
            }
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return [
            'success' => true,
            'favorites' => $this->favoritePresetsOf($identity->userId, $visualizerId)[$visualizerId] ?? [],
        ];
    }

    /**
     * One account's favourites, by visualizer, oldest first; of all visualizers or of one.
     *
     * @return array<string, list<array{id: string, label: string}>>
     */
    private function favoritePresetsOf(int $userId, ?string $visualizerId): array
    {
        $statement = $this->database->prepare(
            'SELECT visualizer_id, preset_id, preset_label FROM visualizer_favorites
              WHERE user_id = :user_id' . ($visualizerId === null ? '' : ' AND visualizer_id = :visualizer_id') . '
              ORDER BY created_at, preset_id'
        );
        $statement->execute(['user_id' => $userId] + ($visualizerId === null ? [] : ['visualizer_id' => $visualizerId]));
        $favorites = [];
        foreach ($statement->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $favorites[(string) $row['visualizer_id']][] = [
                'id' => (string) $row['preset_id'],
                'label' => (string) $row['preset_label'],
            ];
        }
        return $favorites;
    }

    /**
     * A preset's identifier or label: valid UTF-8 without control characters, at most 255 characters (the column), taken
     * exactly as sent — an identifier is matched character for character, so nothing is trimmed off it.
     */
    private static function presetText(mixed $value, bool $mayBeEmpty): string
    {
        if (!is_string($value) || ($value === '' && !$mayBeEmpty)
            || preg_match('//u', $value) !== 1 || preg_match('/[\x00-\x1F\x7F]/u', $value) === 1
            || mb_strlen($value, 'UTF-8') > 255) {
            throw new BridgeRequestException();
        }
        return $value;
    }

    /**
     * Parse a stored comma separated list into recognised identifiers only.
     *
     * @return array<int, string>
     */
    public static function knownVisualizers(string $stored): array
    {
        if ($stored === '') {
            return [];
        }
        $seen = [];
        foreach (explode(',', $stored) as $candidate) {
            $candidate = trim($candidate);
            if (in_array($candidate, self::FORMER_INTERNAL_VISUALIZERS, true)) {
                $candidate = 'internal';
            }
            if ($candidate !== '' && in_array($candidate, self::VISUALIZER_IDS, true) && !in_array($candidate, $seen, true)) {
                $seen[] = $candidate;
            }
        }
        return $seen;
    }

    /**
     * A posted list with the former internal ids folded into 'internal' (first place wins), anything that is not a list
     * of strings handed back unchanged for the checks to refuse.
     */
    public static function withoutFormerVisualizers(mixed $ids): mixed
    {
        if (!is_array($ids) || !array_is_list($ids)) {
            return $ids;
        }
        $folded = [];
        foreach ($ids as $id) {
            if (!is_string($id)) {
                return $ids;
            }
            if (in_array($id, self::REMOVED_VISUALIZERS, true)) {
                continue;
            }
            $id = in_array($id, self::FORMER_INTERNAL_VISUALIZERS, true) ? 'internal' : $id;
            if (!in_array($id, $folded, true)) {
                $folded[] = $id;
            }
        }
        return $folded;
    }
}
