<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** The settings of the whole installation. */
final class AppSettings
{
    public const DOWNLOAD_SPEEDS = ['download_speed_one', 'download_speed_all'];
    /** Icon styles of Font Awesome Pro the panel may choose — four families in four weights. */
    private const ICON_PACKS = ['free', 'pro'];
    private const ICON_STYLES = ['classic-solid', 'classic-regular', 'classic-light', 'classic-thin', 'duotone-solid', 'duotone-regular', 'duotone-light', 'duotone-thin', 'sharp-solid', 'sharp-regular', 'sharp-light', 'sharp-thin', 'sharp-duotone-solid', 'sharp-duotone-regular', 'sharp-duotone-light', 'sharp-duotone-thin'];

    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->trail = new AuditLog($database);
    }

    /**
     * @param array<string, mixed> $payload
     * @param (callable(): void)|null $beforeSecurity called before a change of who may come in and how
     */
    public function saveAdminSettings(Identity $identity, array $payload, ?callable $beforeSecurity = null): array
    {
        Access::assertAdmin($identity);
        // Every setting is optional: absent means "leave as it is".
        $libraryUpdates = [];
        $sorts = LibraryBrowser::SORTS;
        if (array_key_exists('music_sort', $payload)) {
            $libraryUpdates['music_sort'] = Input::enumValue($payload['music_sort'], $sorts);
        }
        if (array_key_exists('movies_sort', $payload)) {
            $libraryUpdates['movies_sort'] = Input::enumValue($payload['movies_sort'], $sorts);
        }
        if (array_key_exists('account_page_size', $payload)) {
            $libraryUpdates['account_page_size'] = (string) Input::boundedNumber($payload['account_page_size'], 10, 100, true);
        }
        if (array_key_exists('compatibility_audio_profile', $payload)) {
            $audioProfiles = ['stereo_low', 'stereo_standard', 'stereo_high', 'surround_aac'];
            $libraryUpdates['compatibility_audio_profile'] = Input::enumValue($payload['compatibility_audio_profile'], $audioProfiles);
        }
        if (array_key_exists('compatibility_video_profile', $payload)) {
            $videoProfiles = ['native_copy', 'h264_fallback'];
            $libraryUpdates['compatibility_video_profile'] = Input::enumValue($payload['compatibility_video_profile'], $videoProfiles);
        }
        if (array_key_exists('playback_threshold_percent', $payload)) {
            $libraryUpdates['playback_threshold_percent'] = (string) Input::boundedNumber($payload['playback_threshold_percent'], 1, 100, true);
        }
        if (array_key_exists('video_buffer_seconds', $payload)) {
            // How far ahead the player loads a film in compatibility mode; 0
            // leaves it to the browser (a few seconds) as before.
            $libraryUpdates['video_buffer_seconds'] = (string) Input::boundedNumber($payload['video_buffer_seconds'], 0, 600, true);
        }
        foreach (self::DOWNLOAD_SPEEDS as $key) {
            if (array_key_exists($key, $payload)) {
                $libraryUpdates[$key] = (string) Input::boundedNumber($payload[$key], 0, 100000, true);
            }
        }
        if (array_key_exists('library_watch_minutes', $payload)) {
            $libraryUpdates['library_watch_minutes'] = (string) Input::boundedNumber($payload['library_watch_minutes'], 1, 60, true);
        }
        foreach (['title_lookup_enabled', 'cache_cleaning', 'library_watch', ServerHealth::LETTERS_SETTING] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $libraryUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        if (array_key_exists('dock_collapse_desktop', $payload)) {
            if (!is_bool($payload['dock_collapse_desktop'])) {
                throw new BridgeRequestException();
            }
            $libraryUpdates['dock_collapse_desktop'] = $payload['dock_collapse_desktop'] ? '1' : '0';
        }
        if (array_key_exists('audio_cache_gb', $payload)) {
            $libraryUpdates['audio_cache_gb'] = (string) Input::boundedNumber($payload['audio_cache_gb'], 0, 1000, true);
        }
        if (array_key_exists('icon_pack', $payload)) {
            $libraryUpdates['icon_pack'] = Input::enumValue($payload['icon_pack'], self::ICON_PACKS);
        }
        if (array_key_exists('icon_style', $payload)) {
            $libraryUpdates['icon_style'] = Input::enumValue($payload['icon_style'], self::ICON_STYLES);
        }
        // The order and the enabled set travel together: which plugins count as "unknown to this client" is read off
        // the order, so one without the other cannot be interpreted.
        if (array_key_exists('visualizer_order', $payload) || array_key_exists('visualizer_enabled', $payload)) {
            $visualizerIds = Visualizers::VISUALIZER_IDS;
            // Accept any subset and fill the rest in canonical order rather than demanding an exact-length list.
            $visualizerOrder = Visualizers::withoutFormerVisualizers($payload['visualizer_order'] ?? null);
            if (!is_array($visualizerOrder) || !array_is_list($visualizerOrder)
                || count(array_unique($visualizerOrder)) !== count($visualizerOrder)
                || array_diff($visualizerOrder, $visualizerIds) !== []) {
                throw new BridgeRequestException();
            }
            $clientKnew = $visualizerOrder;
            foreach ($visualizerIds as $knownId) {
                if (!in_array($knownId, $visualizerOrder, true)) {
                    $visualizerOrder[] = $knownId;
                }
            }
            $visualizerEnabled = Visualizers::withoutFormerVisualizers($payload['visualizer_enabled'] ?? null);
            if (!is_array($visualizerEnabled) || !array_is_list($visualizerEnabled)
                || count(array_unique($visualizerEnabled)) !== count($visualizerEnabled)
                || array_diff($visualizerEnabled, $visualizerIds) !== []) {
                throw new BridgeRequestException();
            }
            // A plugin the client never heard of stays enabled instead of being
            // switched off by an older panel that simply could not list it.
            foreach (array_diff($visualizerIds, $clientKnew) as $missingId) {
                if (!in_array($missingId, $visualizerEnabled, true)) {
                    $visualizerEnabled[] = $missingId;
                }
            }
            $libraryUpdates['visualizer_order'] = implode(',', $visualizerOrder);
            $libraryUpdates['visualizer_enabled'] = implode(',', $visualizerEnabled);
        }
        // Absent means "leave unchanged", not "off".
        $securityUpdates = [];
        foreach (['registration_enabled', 'registration_requires_activation',
            'captcha_protect_login', 'captcha_protect_registration', 'guest_links_enabled'] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $securityUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        if (array_key_exists(SessionStore::SETTING, $payload)) {
            $securityUpdates[SessionStore::SETTING] = (string) Input::boundedNumber($payload[SessionStore::SETTING], 1, SessionStore::MAXIMUM_DAYS, true);
        }
        if (array_key_exists('unconfirmed_account_days', $payload)) {
            $securityUpdates['unconfirmed_account_days'] = (string) Input::boundedNumber($payload['unconfirmed_account_days'], 0, 365, true);
        }
        if (array_key_exists('captcha_provider', $payload)) {
            if (!in_array($payload['captcha_provider'], CaptchaGuard::PROVIDERS, true)) {
                throw new BridgeRequestException();
            }
            $securityUpdates['captcha_provider'] = (string) $payload['captcha_provider'];
        }
        // Every provider keeps its own pair of keys (CaptchaGuard).
        foreach (CaptchaGuard::KEYED_PROVIDERS as $keyed) {
            // Absent means "leave as is" and empty string means "clear it", so an
            // admin can save the form without retyping a secret they cannot read.
            foreach ([CaptchaGuard::siteKeySetting($keyed), CaptchaGuard::secretSetting($keyed)] as $key) {
                if (array_key_exists($key, $payload)) {
                    if (!is_string($payload[$key]) || strlen($payload[$key]) > 191) {
                        throw new BridgeRequestException('Klucz ochrony przed robotami zawiera niedozwolone znaki.');
                    }
                    $securityUpdates[$key] = trim($payload[$key]);
                }
            }
        }
        if (array_key_exists('captcha_login_mode', $payload)) {
            $securityUpdates['captcha_login_mode'] = Input::enumValue($payload['captcha_login_mode'], CaptchaGuard::LOGIN_MODES);
        }
        if (array_key_exists('captcha_login_after', $payload)) {
            $securityUpdates['captcha_login_after'] = (string) Input::boundedNumber($payload['captcha_login_after'], 1, 50, true);
        }
        if (array_key_exists('captcha_v3_min_score', $payload)) {
            $securityUpdates['captcha_v3_min_score'] = number_format(
                (float) Input::boundedNumber($payload['captcha_v3_min_score'], 0, 1, false), 2, '.', ''
            );
        }
        if (array_key_exists('captcha_pow_max_number', $payload)) {
            $securityUpdates['captcha_pow_max_number'] = (string) Input::boundedNumber(
                $payload['captcha_pow_max_number'], ProofOfWork::MIN_MAX_NUMBER, ProofOfWork::MAX_MAX_NUMBER, true
            );
        }
        // The step-up ladder (StepUpGuard): two switches, the pass and the block, and three numbers per context.
        foreach (['stepup_enabled', 'stepup_staff_exempt', 'twofa_require_admins', AccountAlerts::SETTING] as $key) {
            if (array_key_exists($key, $payload)) {
                if (!is_bool($payload[$key])) {
                    throw new BridgeRequestException();
                }
                $securityUpdates[$key] = $payload[$key] ? '1' : '0';
            }
        }
        $ladderNumbers = ['stepup_pass_minutes' => [1, 1440], 'stepup_block_after' => [1, 100], 'stepup_block_minutes' => [1, 10080]];
        foreach (array_keys(StepUpGuard::DEFAULTS) as $context) {
            $ladderNumbers["stepup_{$context}_soft"] = [1, StepUpGuard::MAX_THRESHOLD];
            $ladderNumbers["stepup_{$context}_hard"] = [1, StepUpGuard::MAX_THRESHOLD];
            $ladderNumbers["stepup_{$context}_window"] = [StepUpGuard::MIN_WINDOW, StepUpGuard::MAX_WINDOW];
        }
        foreach ($ladderNumbers as $key => [$minimum, $maximum]) {
            if (array_key_exists($key, $payload)) {
                $securityUpdates[$key] = (string) Input::boundedNumber($payload[$key], $minimum, $maximum, true);
            }
        }
        if ($beforeSecurity !== null && $securityUpdates !== [] && $this->changesSettings($securityUpdates)) {
            $beforeSecurity();
        }
        // Global download quota: a count inside a rolling window of N minutes.
        if (array_key_exists('download_rate_limit', $payload)) {
            $securityUpdates['download_rate_limit'] = (string) Input::boundedNumber(
                $payload['download_rate_limit'], 0, 10000, true
            );
        }
        if (array_key_exists('download_rate_window_minutes', $payload)) {
            $securityUpdates['download_rate_window_minutes'] = (string) Input::boundedNumber(
                $payload['download_rate_window_minutes'], 1, 10080, true
            );
        }
        // Rights of the built-in groups are edited in the group manager only.

        $this->database->beginTransaction();
        try {
            $setting = $this->database->prepare(
                'INSERT INTO app_settings (setting_key, setting_value) VALUES (:setting_key, :setting_value)
                 ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)'
            );
            foreach ($libraryUpdates + $securityUpdates as $key => $value) {
                $setting->execute(['setting_key' => $key, 'setting_value' => $value]);
            }
            // Never record a raw captcha secret: the ledger would keep it in
            // cleartext even though every read path only reports whether one is set.
            $audited = $payload;
            foreach (array_keys($audited) as $auditedKey) {
                if (str_starts_with((string) $auditedKey, 'captcha_secret_key')) {
                    $audited[$auditedKey] = $audited[$auditedKey] === '' ? '' : '[redacted]';
                }
            }
            $this->trail->audit($identity->userId, 'settings.update', 'application', 'media-server', $audited);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'settings' => $this->settingsSnapshot(true)];
    }

    /**
     * Whether these would change what is in force.
     *
     * @param array<string, string> $updates
     */
    private function changesSettings(array $updates): bool
    {
        $marks = implode(', ', array_fill(0, count($updates), '?'));
        $statement = $this->database->prepare("SELECT setting_key, setting_value FROM app_settings WHERE setting_key IN ({$marks})");
        $statement->execute(array_keys($updates));
        $stored = $statement->fetchAll(PDO::FETCH_KEY_PAIR);
        $inForce = $this->settingsSnapshot(true);
        foreach ($inForce['stepup_thresholds'] as $context => $numbers) {
            foreach ($numbers as $name => $number) {
                $inForce["stepup_{$context}_{$name}"] = $number;
            }
        }
        foreach ($updates as $key => $value) {
            $default = $inForce[$key] ?? '';
            $current = $stored[$key] ?? match (true) {
                is_bool($default) => $default ? '1' : '0',
                is_float($default) => number_format($default, 2, '.', ''),
                default => (string) $default,
            };
            if ($current !== $value) {
                return true;
            }
        }
        return false;
    }

    public function storedSetting(string $key, string $fallback): string
    {
        $statement = $this->database->prepare('SELECT setting_value FROM app_settings WHERE setting_key = :key LIMIT 1');
        $statement->execute(['key' => $key]);
        $value = $statement->fetchColumn();
        return is_string($value) ? $value : $fallback;
    }

    /**
     * The application settings as the interface reads them.
     *
     * @return array<string, mixed>
     */
    public function settingsSnapshot(bool $forOperator = false): array
    {
        $defaultVisualizerOrder = Visualizers::VISUALIZER_IDS;
        $settings = ['music_sort' => 'path_asc', 'movies_sort' => 'title_asc', 'account_page_size' => 20,
            'compatibility_audio_profile' => 'stereo_standard', 'compatibility_video_profile' => 'native_copy',
            'playback_threshold_percent' => 15, 'video_buffer_seconds' => 60,
            'visualizer_order' => $defaultVisualizerOrder,
            'visualizer_enabled' => $defaultVisualizerOrder,
            'registration_enabled' => false, 'registration_requires_activation' => true,
            SessionStore::SETTING => SessionStore::DEFAULT_DAYS,
            'captcha_provider' => 'none', 'captcha_site_key' => '',
            'captcha_protect_login' => false, 'captcha_protect_registration' => true,
            // Never the secret itself: every signed-in client can read this.
            'captcha_secret_configured' => false,
            'captcha_login_mode' => 'after', 'captcha_login_after' => CaptchaGuard::DEFAULT_LOGIN_AFTER,
            'download_rate_limit' => 0, 'download_rate_window_minutes' => 60,
            // The player's collapse control is a phone affordance by default.
            'dock_collapse_desktop' => false,
            // Links that work without an account are off until somebody turns them on: the safe default for anything
            // that reaches outside the house is "not yet".
            'guest_links_enabled' => false,
            // Genres and years come from there, so it is on until somebody minds.
            'title_lookup_enabled' => true,
            'cache_cleaning' => true, ServerHealth::LETTERS_SETTING => true,
            // New files are scanned after they were left alone for so many minutes (src/media_server/library_watch.py).
            'library_watch' => true, 'library_watch_minutes' => 3,
            // Megabits a second for one download from outside the house and for all of them; 0 is no limit.
            'download_speed_one' => 0, 'download_speed_all' => 0,
            // An account whose address nobody confirmed (housekeeping.py removes it at night); 0 keeps them.
            'unconfirmed_account_days' => 14,
            // Room for music turned into what browsers play (src/media_server/audio.py); 0 turns nothing.
            'audio_cache_gb' => 10,
            // Font Awesome Free unless an administrator picks an installed Pro style.
            'icon_pack' => 'free', 'icon_style' => 'classic-solid'];
        $securityRows = [];
        foreach ($this->database->query('SELECT setting_key, setting_value FROM app_settings')->fetchAll(PDO::FETCH_ASSOC) as $row) {
            $key = (string) ($row['setting_key'] ?? '');
            if (str_starts_with($key, 'captcha_') || str_starts_with($key, 'stepup_') || str_starts_with($key, 'twofa_')) {
                // Read through the classes that own them (below), never echoed raw:
                // among them are the providers' secrets.
                $securityRows[$key] = (string) $row['setting_value'];
                if ($key !== 'captcha_protect_registration' && $key !== 'captcha_provider') {
                    continue;
                }
            }
            if ($key === 'music_sort' || $key === 'movies_sort') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, LibraryBrowser::SORTS, true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'account_page_size') {
                $settings[$key] = max(10, min(100, (int) $row['setting_value']));
            } elseif ($key === 'playback_threshold_percent') {
                $settings[$key] = max(1, min(100, (int) $row['setting_value']));
            } elseif ($key === 'video_buffer_seconds') {
                $settings[$key] = max(0, min(600, (int) $row['setting_value']));
            } elseif ($key === 'audio_cache_gb') {
                $settings[$key] = max(0, min(1000, (int) $row['setting_value']));
            } elseif (in_array($key, self::DOWNLOAD_SPEEDS, true)) {
                $settings[$key] = max(0, min(100000, (int) $row['setting_value']));
            } elseif ($key === 'library_watch_minutes') {
                $settings[$key] = max(1, min(60, (int) $row['setting_value']));
            } elseif ($key === 'unconfirmed_account_days') {
                $settings[$key] = max(0, min(365, (int) $row['setting_value']));
            } elseif ($key === 'compatibility_audio_profile') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, ['stereo_low', 'stereo_standard', 'stereo_high', 'surround_aac'], true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'compatibility_video_profile') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, ['native_copy', 'h264_fallback'], true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === 'visualizer_order') {
                // Keep what is recognised, drop what is not and append anything missing.
                $candidate = Visualizers::knownVisualizers((string) $row['setting_value']);
                foreach ($defaultVisualizerOrder as $knownId) {
                    if (!in_array($knownId, $candidate, true)) {
                        $candidate[] = $knownId;
                    }
                }
                $settings[$key] = $candidate;
                $storedOrder = Visualizers::knownVisualizers((string) $row['setting_value']);
            } elseif ($key === 'visualizer_enabled') {
                $settings[$key] = Visualizers::knownVisualizers((string) $row['setting_value']);
                $storedEnabled = true;
            } elseif (in_array($key, ['registration_enabled', 'registration_requires_activation',
                'captcha_protect_registration', 'dock_collapse_desktop',
                'guest_links_enabled', 'title_lookup_enabled', 'cache_cleaning', 'library_watch', ServerHealth::LETTERS_SETTING], true)) {
                $settings[$key] = (string) $row['setting_value'] === '1';
            } elseif ($key === 'download_rate_limit') {
                $settings[$key] = max(0, min(10000, (int) $row['setting_value']));
            } elseif ($key === 'download_rate_window_minutes') {
                $settings[$key] = max(1, min(10080, (int) $row['setting_value']));
            } elseif ($key === 'captcha_provider') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, CaptchaGuard::PROVIDERS, true)) {
                    $settings[$key] = $candidate;
                }
            } elseif ($key === SessionStore::SETTING) {
                $settings[$key] = SessionStore::days($row['setting_value']);
            } elseif ($key === 'icon_pack' || $key === 'icon_style') {
                $candidate = (string) $row['setting_value'];
                if (in_array($candidate, $key === 'icon_pack' ? self::ICON_PACKS : self::ICON_STYLES, true)) {
                    $settings[$key] = $candidate;
                }
            } elseif (array_key_exists($key, $settings)) {
                $settings[$key] = (string) $row['setting_value'];
            }
        }
        // Captcha, as CaptchaGuard reads it, so the panel shows exactly what the
        // bridge will do. Whether a secret is set — never the secret.
        $guard = new CaptchaGuard($securityRows);
        $settings['captcha_site_key'] = $guard->siteKey();
        $settings['captcha_secret_configured'] = in_array($guard->provider(), CaptchaGuard::KEYED_PROVIDERS, true)
            && ($securityRows[CaptchaGuard::secretSetting($guard->provider())] ?? '') !== '';
        $settings['captcha_login_mode'] = $guard->loginMode();
        $settings['captcha_login_after'] = $guard->loginAfter();
        $settings['captcha_protect_login'] = $guard->loginMode() === 'always';
        if ($forOperator) {
            $settings['captcha_site_keys'] = [];
            $settings['captcha_secrets_configured'] = [];
            foreach (CaptchaGuard::KEYED_PROVIDERS as $keyed) {
                $settings['captcha_site_keys'][$keyed] = $guard->siteKey($keyed);
                $settings['captcha_secrets_configured'][$keyed] = ($securityRows[CaptchaGuard::secretSetting($keyed)] ?? '') !== '';
            }
            $settings['captcha_v3_min_score'] = $guard->minScore();
            $settings['captcha_pow_max_number'] = ProofOfWork::clampMaxNumber($securityRows['captcha_pow_max_number'] ?? null);
            $ladder = new StepUpGuard($this->database, $securityRows);
            $settings['stepup_enabled'] = $ladder->enabled();
            $settings['stepup_staff_exempt'] = $ladder->staffExempt();
            $settings['stepup_pass_minutes'] = intdiv($ladder->passSeconds(), 60);
            $settings['stepup_block_after'] = $ladder->blockAfter();
            $settings['stepup_block_minutes'] = $ladder->blockMinutes();
            $settings['stepup_thresholds'] = [];
            foreach (array_keys(StepUpGuard::DEFAULTS) as $context) {
                $settings['stepup_thresholds'][$context] = $ladder->thresholds($context);
            }
            $settings['twofa_require_admins'] = ($securityRows['twofa_require_admins'] ?? '0') === '1';
            $settings[AccountAlerts::SETTING] = $this->storedSetting(AccountAlerts::SETTING, '1') !== '0';
        }
        // A plugin no saved order has ever listed is new to this install, not switched off by anybody: it arrives
        // enabled, the same rule the save path applies to plugins an older panel did not know.
        if (isset($storedOrder, $storedEnabled)) {
            foreach (Visualizers::VISUALIZER_IDS as $visualizerId) {
                if (!in_array($visualizerId, $storedOrder, true)
                    && !in_array($visualizerId, $settings['visualizer_enabled'], true)) {
                    $settings['visualizer_enabled'][] = $visualizerId;
                }
            }
        }
        return $settings;
    }
}
