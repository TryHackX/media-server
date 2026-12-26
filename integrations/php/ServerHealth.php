<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;
use RuntimeException;

/** What can stop on a server without anybody noticing, a row for each: the panel shows them, and a letter goes out about what has been wrong for a day. */
final class ServerHealth
{
    public const LETTERS_SETTING = 'health_letters';
    private const STATE_SETTING = 'health_state';
    /** A little less than a day: it is looked at once a day, and not to the second. */
    private const PATIENCE_SECONDS = 23 * 3600;
    private const NIGHT_SECONDS = 48 * 3600;
    private const GIGABYTE = 1073741824;

    /** What a row says in each state, and what to do about it. */
    private const SAYS = [
        'pl' => [
            'service' => ['name' => 'Usługa plików', 'ok' => 'Działa', 'bad' => 'Nie odpowiada, więc nic nie zagra. Uruchom ją na komputerze z serwerem.'],
            'sources' => ['name' => 'Foldery bibliotek', 'ok' => 'Są na swoim miejscu', 'bad' => 'Brakuje folderu. Podłącz dysk albo popraw ścieżkę w instalatorze.', 'unknown' => 'Nie wiadomo, bo usługa plików nie odpowiada'],
            'room' => ['name' => 'Miejsce na dysku serwera', 'ok' => 'Wystarczy', 'warn' => 'Zaczyna go brakować. Zwolnij kilka gigabajtów.', 'bad' => 'Prawie go nie ma, więc baza i miniatury mogą przestać się zapisywać. Zwolnij miejsce.', 'unknown' => 'Nie udało się sprawdzić'],
            'ffmpeg' => ['name' => 'FFmpeg', 'ok' => 'Jest', 'bad' => 'Brakuje go, więc nie ma miniatur, napisów obrazkowych ani trybu zgodnego. Zainstaluj go i wskaż w [stereo] ffmpeg_path.', 'unknown' => 'Nie wiadomo, bo usługa plików nie odpowiada'],
            'night' => ['name' => 'Nocny przebieg', 'ok' => 'Ostatni skończył się dobrze', 'warn' => 'Ostatni nie zrobił wszystkiego. Powód jest w dzienniku przebiegu.', 'bad' => 'Dawno go nie było. Sprawdź zadanie w harmonogramie komputera z serwerem.', 'unknown' => 'Jeszcze żaden się nie zapisał'],
            'schema' => ['name' => 'Baza danych', 'ok' => 'Ma właściwą wersję', 'bad' => 'Ma inną wersję niż program. Uruchom instalator i wybierz aktualizację.'],
            'mail' => ['name' => 'Poczta', 'ok' => 'Listy wychodzą', 'bad' => 'Ostatni list nie wyszedł. Sprawdź ustawienia w [mail].', 'unknown' => 'Nie jest ustawiona, więc serwer nie wysyła listów'],
            'backup' => ['name' => 'Ostatnia kopia', 'ok' => 'Jest świeża', 'warn' => 'Ma już ponad miesiąc. Zrób nową.', 'unknown' => 'Z panelu nie zrobiono jeszcze żadnej'],
            'certificate' => ['name' => 'Certyfikat strony', 'ok' => 'Jest ważny', 'warn' => 'Niedługo się skończy. Odnów go.', 'bad' => 'Skończył się albo skończy się lada dzień. Odnów go, bo przeglądarki przestaną otwierać stronę.', 'unknown' => 'Nie udało się sprawdzić z tego komputera'],
        ],
        'en' => [
            'service' => ['name' => 'The media service', 'ok' => 'Works', 'bad' => 'Does not answer, so nothing will play. Start it on the computer with the server.'],
            'sources' => ['name' => 'Folders of the libraries', 'ok' => 'Are where they should be', 'bad' => 'A folder is missing. Connect the disk, or correct the path in the installer.', 'unknown' => 'Not known, because the media service does not answer'],
            'room' => ['name' => 'Room on the server\'s disk', 'ok' => 'Enough', 'warn' => 'Is running short. Free a few gigabytes.', 'bad' => 'There is almost none, so the database and the thumbnails may stop being saved. Free some room.', 'unknown' => 'Could not be checked'],
            'ffmpeg' => ['name' => 'FFmpeg', 'ok' => 'Is there', 'bad' => 'Is missing, so there are no thumbnails, no picture subtitles and no compatibility mode. Install it and name it in [stereo] ffmpeg_path.', 'unknown' => 'Not known, because the media service does not answer'],
            'night' => ['name' => 'The run at night', 'ok' => 'The last one ended well', 'warn' => 'The last one did not do everything. The log of the run says why.', 'bad' => 'There has been none for a long time. Look at the scheduled task on the computer with the server.', 'unknown' => 'None has been noted yet'],
            'schema' => ['name' => 'The database', 'ok' => 'Has the right version', 'bad' => 'Has another version than the program. Run the installer and choose the update.'],
            'mail' => ['name' => 'Mail', 'ok' => 'Letters go out', 'bad' => 'The last letter did not go out. Check the settings in [mail].', 'unknown' => 'Is not set up, so the server sends no letters'],
            'backup' => ['name' => 'The last copy', 'ok' => 'Is fresh', 'warn' => 'Is more than a month old. Make a new one.', 'unknown' => 'None has been made in the panel yet'],
            'certificate' => ['name' => 'The certificate of the site', 'ok' => 'Is valid', 'warn' => 'Ends soon. Renew it.', 'bad' => 'Has ended, or ends any day now. Renew it, or browsers will stop opening the site.', 'unknown' => 'Could not be checked from this computer'],
        ],
    ];

    /** @param array<string, mixed> $config */
    public function __construct(
        private readonly PDO $database,
        private readonly MediaService $service,
        private readonly Mailer $mailer,
        private readonly array $config
    ) {
    }

    /** @return list<array{key:string,state:string,name:string,says:string,detail:string}> */
    public function rows(string $language): array
    {
        $rows = [];
        foreach ($this->states() as $key => [$state, $detail]) {
            $rows[] = ['key' => $key, 'state' => $state, 'name' => self::SAYS[$language][$key]['name'], 'says' => self::SAYS[$language][$key][$state], 'detail' => $detail];
        }
        return $rows;
    }

    /**
     * For the scheduled run: a letter to the administrators about what has been wrong for a day, once, and another when it
     * is right again.
     *
     * @return array{told:list<string>,over:list<string>}
     */
    public function tell(string $link, ?int $now = null): array
    {
        $now ??= time();
        $settings = new AppSettings($this->database);
        $known = json_decode($settings->storedSetting(self::STATE_SETTING, ''), true);
        $known = is_array($known) ? $known : [];
        $canTell = !$this->mailer->usesSpool() && $settings->storedSetting(self::LETTERS_SETTING, '1') !== '0';
        $told = $over = $next = [];
        foreach ($this->states() as $key => [$state]) {
            $before = is_array($known[$key] ?? null) ? $known[$key] : null;
            if ($state !== 'bad') {
                // What cannot be checked right now is not over yet.
                if ($state === 'unknown' && $before !== null) {
                    $next[$key] = $before;
                } elseif (($before['told'] ?? false) === true && $canTell) {
                    $over[] = $key;
                }
                continue;
            }
            $next[$key] = $before ?? ['since' => $now, 'told' => false];
            if ($next[$key]['told'] !== true && $canTell && $now - (int) $next[$key]['since'] >= self::PATIENCE_SECONDS) {
                $told[] = $key;
            }
        }
        if (($told !== [] || $over !== []) && $this->write($told, $over, $link)) {
            foreach ($told as $key) {
                $next[$key]['told'] = true;
            }
        } elseif ($over !== []) {
            foreach ($over as $key) {
                $next[$key] = $known[$key];
            }
        }
        $this->database->prepare(
            'INSERT INTO app_settings (setting_key, setting_value) VALUES (:name, :state) ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)'
        )->execute(['name' => self::STATE_SETTING, 'state' => json_encode((object) $next, JSON_THROW_ON_ERROR)]);
        return ['told' => $told, 'over' => $over];
    }

    /**
     * @param list<string> $told
     * @param list<string> $over
     */
    private function write(array $told, array $over, string $link): bool
    {
        $sent = 0;
        $administrators = $this->database->query(
            "SELECT username, email, preferences_json FROM users
              WHERE role IN ('admin', 'super_admin') AND is_guest = 0 AND is_active = 1 AND disabled_at IS NULL AND email IS NOT NULL AND email <> ''"
        )->fetchAll(PDO::FETCH_ASSOC);
        foreach ($administrators as $one) {
            $language = AccountMail::languageOf($one['preferences_json']);
            $line = static fn (string $key, string $state): string => '  · ' . self::SAYS[$language][$key]['name'] . ': ' . self::SAYS[$language][$key][$state];
            [$subject, $text] = AccountMail::letter($told === [] ? 'server_well' : 'server_trouble', $language, [
                'name' => (string) $one['username'],
                'what' => implode("\n", $told === [] ? array_map(static fn (string $key): string => '  · ' . self::SAYS[$language][$key]['name'], $over) : array_map(static fn (string $key): string => $line($key, 'bad'), $told)),
                'link' => $link,
            ]);
            try {
                $this->mailer->send((string) $one['email'], $subject, $text);
                $sent++;
            } catch (RuntimeException $error) {
                error_log('TryHackX bridge: a letter about the server did not go out: ' . $error->getMessage());
            }
        }
        return $sent > 0;
    }

    /** @return array<string, array{0:string,1:string}> what each thing is like, `ok`, `warn`, `bad` or `unknown`, and a word about it */
    private function states(): array
    {
        $said = null;
        try {
            $said = $this->service->post('/v1/stats/health', []);
        } catch (RuntimeException) {
        }
        $missing = $said === null ? [] : array_column(array_filter($said['sources'] ?? [], static fn (array $source): bool => ($source['available'] ?? false) !== true), 'slug');
        $free = is_array($said['room'] ?? null) ? (int) $said['room']['free_bytes'] : null;
        return [
            'service' => $said === null ? ['bad', ''] : ['ok', (string) ($said['version'] ?? '')],
            'sources' => $said === null ? ['unknown', ''] : [$missing === [] ? 'ok' : 'bad', implode(', ', $missing)],
            'room' => $free === null ? ['unknown', ''] : [$free < self::GIGABYTE ? 'bad' : ($free < 5 * self::GIGABYTE ? 'warn' : 'ok'), intdiv($free, self::GIGABYTE) . ' GB'],
            'ffmpeg' => $said === null ? ['unknown', ''] : [($said['ffmpeg'] ?? false) === true ? 'ok' : 'bad', ''],
            'night' => $this->night(),
            'schema' => $this->schema(),
            'mail' => $this->mail(),
            'backup' => $this->backup(),
            'certificate' => $this->certificate(),
        ];
    }

    /** @return array{0:string,1:string} */
    private function night(): array
    {
        $last = json_decode((new AppSettings($this->database))->storedSetting('maintenance_last', ''), true);
        $at = is_array($last) ? strtotime((string) ($last['at'] ?? '')) : false;
        if ($at === false) {
            return ['unknown', ''];
        }
        if (time() - $at > self::NIGHT_SECONDS) {
            return ['bad', gmdate('Y-m-d H:i', $at) . ' UTC'];
        }
        $failed = is_array($last['failed'] ?? null) ? $last['failed'] : [];
        return [$failed === [] ? 'ok' : 'warn', implode(', ', $failed)];
    }

    /** @return array{0:string,1:string} */
    private function schema(): array
    {
        $versions = (new IndexingStatus($this->database))->schemaVersions();
        return [$versions['program'] === null || $versions['program'] === $versions['database'] ? 'ok' : 'bad', (string) $versions['database']];
    }

    /** @return array{0:string,1:string} */
    private function mail(): array
    {
        if ($this->mailer->usesSpool()) {
            return ['unknown', ''];
        }
        $failures = $this->mailer->failures();
        return $failures === [] ? ['ok', ''] : ['bad', (string) ($failures[0]['detail'] ?? '')];
    }

    /** @return array{0:string,1:string} */
    private function backup(): array
    {
        $last = json_decode((new AppSettings($this->database))->storedSetting('backup_last', ''), true);
        $at = is_array($last) ? strtotime((string) ($last['at'] ?? '')) : false;
        return $at === false ? ['unknown', ''] : [time() - $at > 31 * 86400 ? 'warn' : 'ok', gmdate('Y-m-d', $at) . ', ' . (string) ($last['file'] ?? '')];
    }

    /** @return array{0:string,1:string} */
    private function certificate(): array
    {
        $address = parse_url((string) ($this->config['app']['base_url'] ?? ''));
        if (!is_array($address) || ($address['scheme'] ?? '') !== 'https' || !isset($address['host']) || !function_exists('openssl_x509_parse')) {
            return ['unknown', ''];
        }
        // Only its date is asked about, so one that cannot be trusted is read as well.
        $context = stream_context_create(['ssl' => ['capture_peer_cert' => true, 'verify_peer' => false, 'verify_peer_name' => false, 'SNI_enabled' => true, 'peer_name' => $address['host']]]);
        $line = @stream_socket_client('ssl://' . $address['host'] . ':' . ($address['port'] ?? 443), $code, $why, 4, STREAM_CLIENT_CONNECT, $context);
        $found = $line === false ? null : (stream_context_get_params($line)['options']['ssl']['peer_certificate'] ?? null);
        $facts = $found === null ? false : openssl_x509_parse($found);
        if ($line !== false) {
            fclose($line);
        }
        if (!is_array($facts) || !isset($facts['validTo_time_t'])) {
            return ['unknown', ''];
        }
        $days = (int) floor(($facts['validTo_time_t'] - time()) / 86400);
        return [$days < 3 ? 'bad' : ($days < 14 ? 'warn' : 'ok'), gmdate('Y-m-d', $facts['validTo_time_t'])];
    }
}
