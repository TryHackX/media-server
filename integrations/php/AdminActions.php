<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use RuntimeException;

/** The panel. Who may be here is asked before (Actions::TABLE) and again by what it calls. */
final class AdminActions
{
    private const ROOT_PATTERN = '/^[a-z][a-z0-9_-]{0,31}$/D';
    /** For how long one press of "send now" may send letters. */
    private const LETTER_SECONDS = 20.0;

    private readonly TitleReview $titles;
    private readonly UserAdmin $users;

    public function __construct(private readonly Context $context)
    {
        $this->titles = new TitleReview($context->database);
        $this->users = new UserAdmin($context->database);
    }

    /** @return array<string, mixed> */
    public function overview(Request $request, Identity $identity): array
    {
        $context = $this->context;
        $overview = $this->indexing()->adminOverview($identity);
        $withTwoFactor = array_flip($context->twoFactor->enabledUserIds());
        $overview['users'] = array_map(
            static fn (array $user): array => $user + ['two_factor' => isset($withTwoFactor[(int) $user['id']])],
            $overview['users']
        );
        return ['admin' => $overview + [
            'groups' => (new PermissionGroups($context->database))->all(),
            'stepup' => $context->ladder->recentSubjects(),
            'title_lookup_locked' => !$context->config['titles']['enabled'],
            'sends_mail' => !$context->mailer()->usesSpool(),
            'notices' => $this->notices(),
        ]];
    }

    /** @return array<string, mixed> */
    public function health(Request $request, Identity $identity): array
    {
        $context = $this->context;
        $health = new ServerHealth($context->database, $context->service(), $context->mailer(), $context->config);
        return ['health' => ['rows' => $health->rows((new Preferences($context->database))->preferences($identity)['language'] === 'en' ? 'en' : 'pl')]];
    }

    /**
     * How the copy of the settings, the keys and the database goes; with `operation` "start", make one.
     *
     * @return array<string, mixed>
     */
    public function backup(Request $request, Identity $identity): array
    {
        $start = $request->text('operation', 'status') === 'start';
        if ($start) {
            $this->context->requireConfirmed($identity);
        }
        $said = $this->context->service()->post('/v1/stats/backup', $start
            ? ['operation' => 'start', 'language' => (new Preferences($this->context->database))->preferences($identity)['language']]
            : ['operation' => 'status']);
        if ($start && $said['ready'] === true) {
            (new AuditLog($this->context->database))->audit($identity->userId, 'backup.start', 'settings', null);
        }
        return ['backup' => ['ready' => $said['ready'] === true, 'state' => (string) $said['state'],
            'reason' => is_string($said['reason'] ?? null) ? IndexingStatus::toldNote($said['reason']) : null]];
    }

    /** @return array<string, mixed> */
    public function activity(Request $request, Identity $identity): array
    {
        return ['activity' => (new AuditLog($this->context->database))->activityLog(
            $identity,
            $request->text('event', ''),
            $request->optionalId('actor'),
            $request->number('page', 1, 1, 10000),
            $request->number('limit', 25, 1, 100)
        )];
    }

    /** @return array<string, mixed> */
    public function indexingStatus(Request $request, Identity $identity): array
    {
        return ['indexing' => $this->indexing()->indexingStatus($identity)];
    }

    /** @return array<string, mixed> */
    public function duplicates(Request $request, Identity $identity): array
    {
        return ['duplicates' => $this->indexing()->duplicates($identity, $request->number('page', 1, 1, 10000), $request->number('limit', 50, 1, 100))];
    }

    /** @return array<string, mixed> */
    public function titleFolders(Request $request, Identity $identity): array
    {
        return ['folders' => $this->titles->titleLookupFolders($identity, $request->text('status', 'review'))];
    }

    /** @return array<string, mixed> */
    public function titleFolder(Request $request, Identity $identity): array
    {
        return ['works' => $this->titles->titleLookupFolderWorks($identity, $request->text('folder', ''), $request->text('status', 'review'))];
    }

    /** @return array<string, mixed> */
    public function titles(Request $request, Identity $identity): array
    {
        return ['lookups' => $this->titles->titleLookups(
            $identity,
            $request->text('status', 'review'),
            $request->number('page', 1, 1, 10000),
            $request->number('limit', 25, 1, 100)
        )];
    }

    /** @return array<string, mixed> */
    public function decideTitleFolder(Request $request, Identity $identity): array
    {
        return $this->titles->decideTitleLookupFolder($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function decideTitle(Request $request, Identity $identity): array
    {
        return $this->titles->decideTitleLookup($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function settings(Request $request, Identity $identity): array
    {
        $this->context->captcha->assertUsable($request->fields);
        return (new AppSettings($this->context->database))->saveAdminSettings($identity, $request->fields, $this->confirmed($identity));
    }

    public function createUser(Request $request, Identity $identity): never
    {
        if (($request->fields['role'] ?? 'user') !== 'user') {
            $this->context->requireConfirmed($identity);
        }
        $created = $this->users->createUser($identity, $request->fields);
        Response::json(201, $created + ($request->flag('invite') ? ['link' => $this->context->accounts->passwordLink($created['id'])] : []));
    }

    /**
     * A link through which somebody sets the password of their account themselves.
     *
     * @return array<string, mixed>
     */
    public function passwordLink(Request $request, Identity $identity): array
    {
        $userId = $request->id('user_id');
        $this->users->assertManageableUser($identity, $userId);
        $this->context->requireConfirmed($identity);
        (new AuditLog($this->context->database))->audit($identity->userId, 'user.password_link', 'user', (string) $userId);
        return ['link' => $this->context->accounts->passwordLink($userId)];
    }

    /** @return array<string, mixed> */
    public function updateUser(Request $request, Identity $identity): array
    {
        $userId = is_int($request->fields['user_id'] ?? null) ? $request->fields['user_id'] : 0;
        return $this->context->alerts()->watch($userId, $identity->userId, fn (): array => $this->users->updateUser($identity, $request->fields, $this->confirmed($identity)));
    }

    /** @return array<string, mixed> */
    public function activateUser(Request $request, Identity $identity): array
    {
        return $this->users->activateUser($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function deleteUser(Request $request, Identity $identity): array
    {
        if (!$request->flag('dry_run')) {
            $this->context->requireConfirmed($identity);
        }
        return $this->users->deleteUser($identity, $request->fields, $this->context->mailer()->forget(...));
    }

    /** @return array<string, mixed> */
    public function resendActivation(Request $request, Identity $identity): array
    {
        return ['success' => true, 'spooled' => $this->context->accounts->adminResendActivation($request->id('user_id'))];
    }

    /** @return array<string, mixed> */
    public function resetSecondFactor(Request $request, Identity $identity): array
    {
        $userId = $request->id('user_id');
        $this->users->assertManageableUser($identity, $userId);
        $this->context->requireConfirmed($identity);
        $removed = $this->context->alerts()->watch($userId, $identity->userId, fn (): bool => $this->context->twoFactor->disable($userId));
        (new AuditLog($this->context->database))->audit($identity->userId, 'user.twofa_reset', 'user', (string) $userId, ['had_two_factor' => $removed]);
        return ['success' => true, 'removed' => $removed];
    }

    /** @return array<string, mixed> */
    public function saveGroup(Request $request, Identity $identity): array
    {
        return $this->users->saveGroup($identity, $request->fields);
    }

    /** @return array<string, mixed> */
    public function deleteGroup(Request $request, Identity $identity): array
    {
        return $this->users->deleteGroup($identity, $request->id('id'), $request->optionalId('replacement_id'));
    }

    /** @return array<string, mixed> */
    public function release(Request $request, Identity $identity): array
    {
        $this->context->ladder->release($request->text('subject'), $identity->userId);
        return ['success' => true, 'stepup' => $this->context->ladder->recentSubjects()];
    }

    /**
     * The panel's "send now": ignores the weekly wait, never the choice. Whoever is left when the time is up comes back
     * as `deferred`, for the next press or the scheduled run.
     *
     * @return array<string, mixed>
     */
    public function sendDigest(Request $request, Identity $identity): array
    {
        return (new LibraryDigest($this->context->database, $this->context->mailer(), $this->context->baseUrl()))
            ->run(true, null, self::LETTER_SECONDS) + ['success' => true];
    }

    /** A whole source by its name, or one folder of a library by its number. */
    public function scan(Request $request, Identity $identity): never
    {
        $directory = $request->optionalId('directory_id');
        if ($directory !== null) {
            $place = (new LibraryFolders($this->context->database))->directory($request->text('kind'), $directory);
            Response::json(202, ['scan' => $this->context->service()->post('/v1/catalog-scan', ['root' => $place['root_slug'], 'kind' => $place['root_kind']]
                + ($place['relative_path'] === '' ? [] : ['folder' => $place['relative_path']]))]);
        }
        $kind = $request->text('kind');
        if (!in_array($kind, ['music', 'movies', 'mixed'], true)) {
            throw new BridgeRequestException();
        }
        Response::json(202, ['scan' => $this->context->service()->post('/v1/catalog-scan', ['root' => $this->root($request), 'kind' => $kind])]);
    }

    public function subtitles(Request $request, Identity $identity): never
    {
        $result = $this->context->service()->post('/v1/subtitle-cache', $request->fields);
        $started = $request->text('operation', 'status') === 'start' && ($result['state'] ?? '') !== 'running';
        Response::json($started ? 202 : 200, ['subtitles' => $result]);
    }

    public function readFiles(Request $request, Identity $identity): never
    {
        $result = $this->context->service()->post('/v1/metadata-worker', ['limit' => $request->number('limit', 200, 1, 100000)]);
        Response::json(self::startedStatus($result), ['metadata' => $result]);
    }

    /** One file, or every failed reading. */
    public function readFailedAgain(Request $request, Identity $identity): never
    {
        $requeued = $this->indexing()->retryMetadataJobs($identity, $request->optionalId('media_item_id'));
        if ($requeued === 0) {
            Response::json(200, ['requeued' => 0, 'metadata' => null]);
        }
        try {
            $result = $this->context->service()->post('/v1/metadata-worker', ['limit' => min(100000, $requeued)]);
        } catch (RuntimeException $error) {
            // Queued all the same: the next run, scheduled or by hand, reads them.
            error_log('TryHackX bridge: metadata worker not started after retry: ' . $error->getMessage());
            Response::json(200, ['requeued' => $requeued, 'metadata' => ['status' => 'not_started']]);
        }
        Response::json(self::startedStatus($result), ['requeued' => $requeued, 'metadata' => $result]);
    }

    public function lookTitlesUp(Request $request, Identity $identity): never
    {
        $result = $this->context->service()->post('/v1/title-worker', ['limit' => $request->number('limit', 50, 1, 5000), 'root' => $this->root($request, 'movies')]);
        Response::json(self::startedStatus($result), ['title_worker' => $result]);
    }

    /** @return array<string, mixed> */
    public function statistics(Request $request, Identity $identity): array
    {
        return ['stats' => $this->context->service()->post('/v1/stats', ['hours' => $request->number('hours', 24, 1, 720)])];
    }

    /**
     * What in the configuration keeps something from working.
     *
     * @return list<array<string, mixed>>
     */
    private function notices(): array
    {
        $context = $this->context;
        $notices = $context->mailer()->failures();
        foreach ($context->config['proxy']['unreadable'] ?? [] as $entry) {
            $notices[] = ['text' => 'Adres w [proxy] trusted jest nieczytelny, więc wszyscy goście za tym pośrednikiem liczą się jako jeden', 'detail' => $entry];
        }
        if (isset($_SERVER['HTTP_X_FORWARDED_FOR']) && !TrustedProxy::isTrusted($context->remoteAddress, $context->trustedProxies)) {
            $notices[] = ['text' => 'Strona działa za pośrednikiem, którego nie ma w [proxy] trusted, więc wszyscy goście liczą się jako jeden', 'detail' => $context->remoteAddress];
        }
        $security = $context->config['mail']['security'] ?? 'starttls';
        if (!in_array($security, Mailer::SECURITY, true)) {
            $notices[] = ['text' => 'Nieznana wartość mail.security, więc poczta nie zostanie wysłana', 'detail' => (string) $security];
        }
        return $notices;
    }

    private function root(Request $request, ?string $default = null): string
    {
        $root = $request->text('root', $default);
        return preg_match(self::ROOT_PATTERN, $root) === 1 ? $root : throw new BridgeRequestException();
    }

    /** @return callable(): void */
    private function confirmed(Identity $identity): callable
    {
        return fn () => $this->context->requireConfirmed($identity);
    }

    private function indexing(): IndexingStatus
    {
        return new IndexingStatus($this->context->database);
    }

    /** @param array<string, mixed> $result */
    private static function startedStatus(array $result): int
    {
        return ($result['status'] ?? '') === 'already_running' ? 200 : 202;
    }
}
