<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

use PDO;

/** Accounts and groups, as an administrator manages them. */
final class UserAdmin
{
    private readonly AuditLog $trail;

    public function __construct(private readonly PDO $database)
    {
        $this->trail = new AuditLog($database);
    }

    /** @param array<string, mixed> $payload */
    public function createUser(Identity $identity, array $payload): array
    {
        Access::assertAdmin($identity);
        $username = Input::username($payload['username'] ?? null);
        if (($payload['invite'] ?? false) === true) {
            // Nobody knows this one: whoever is invited sets their own through a link (AccountGateway::passwordLink).
            $password = Encoding::base64Url(random_bytes(32));
        } else {
            $password = Input::password($payload['password'] ?? null);
            $passwordConfirm = $payload['password_confirm'] ?? null;
            if (!is_string($passwordConfirm) || !hash_equals($password, $passwordConfirm)) {
                throw new BridgeRequestException('Hasła nie są identyczne.');
            }
        }
        $role = Input::role($payload['role'] ?? 'user');
        if ($role !== 'user' && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może tworzyć administratorów.');
        }
        $groups = new PermissionGroups($this->database);
        // The group is the single source of truth; the guest flag mirrors it. A
        // legacy panel sending only is_guest still lands in the right system group.
        $groupId = $this->requestedGroupId($groups, $payload, null);
        if ($groupId === null) {
            $groupId = $groups->systemGroupId(
                ($payload['is_guest'] ?? false) === true ? PermissionGroups::GUEST_SLUG : PermissionGroups::USER_SLUG
            );
        }
        $isGuest = $this->guardGuestGroup($groups, $groupId, $role);
        // An account created by hand from the panel has no e-mail to confirm and the operator vouches for it, so it
        // is opened outright — otherwise login() would refuse it under registration_requires_activation until a
        // second manual step.
        $statement = $this->database->prepare(
            'INSERT INTO users (username, password_hash, role, is_guest, is_active, permission_group_id, email_verified_at)
             VALUES (:username, :password_hash, :role, :is_guest, 1, :permission_group_id, CURRENT_TIMESTAMP(6))'
        );
        try {
            $statement->execute([
                'username' => $username,
                'password_hash' => password_hash($password, PASSWORD_DEFAULT),
                'role' => $role,
                'is_guest' => (int) $isGuest,
                'permission_group_id' => $groupId,
            ]);
        } catch (\PDOException $error) {
            if (($error->errorInfo[1] ?? null) === 1062) {
                throw new BridgeRequestException('Konto o tej nazwie już istnieje.');
            }
            throw $error;
        }
        $id = (int) $this->database->lastInsertId();
        $this->trail->audit($identity->userId, 'user.create', 'user', (string) $id, [
            'username' => $username, 'role' => $role, 'permission_group_id' => $groupId,
        ]);
        return ['success' => true, 'id' => $id];
    }

    /**
     * @param array<string, mixed> $payload
     * @return array{success:true,id:int,groups:array<int, array<string, mixed>>}
     */
    public function saveGroup(Identity $identity, array $payload): array
    {
        Access::assertAdmin($identity);
        $groups = new PermissionGroups($this->database);
        $before = array_column($groups->all(), null, 'id');
        $id = $groups->save($payload);
        $all = $groups->all();
        $saved = array_column($all, null, 'id')[$id];
        $was = $before[$id] ?? [];
        unset($saved['members'], $was['members']);
        $changes = [];
        foreach ($saved as $name => $value) {
            if (($was[$name] ?? null) !== $value) {
                $changes[$name] = $was === [] ? $value : ['from' => $was[$name] ?? null, 'to' => $value];
            }
        }
        if ($changes !== []) {
            $this->trail->audit($identity->userId, $was === [] ? 'group.create' : 'group.update', 'group', (string) $id, $was === [] ? ['name' => $saved['name']] : $changes);
        }
        return ['success' => true, 'id' => $id, 'groups' => $all];
    }

    /** @return array{success:true,groups:array<int, array<string, mixed>>} */
    public function deleteGroup(Identity $identity, int $id, ?int $replacementId): array
    {
        Access::assertAdmin($identity);
        $groups = new PermissionGroups($this->database);
        $group = array_column($groups->all(), null, 'id')[$id] ?? null;
        $groups->delete($id, $replacementId);
        $this->trail->audit($identity->userId, 'group.delete', 'group', (string) $id, [
            'name' => $group['name'] ?? '', 'members_moved' => $group['members'] ?? 0, 'moved_to' => $replacementId,
        ]);
        return ['success' => true, 'groups' => $groups->all()];
    }

    /**
     * Group id from a payload, validated; null when absent or explicitly cleared.
     *
     * @param array<string, mixed> $payload
     */
    private function requestedGroupId(PermissionGroups $groups, array $payload, ?int $fallback): ?int
    {
        if (!array_key_exists('permission_group_id', $payload)) {
            return $fallback;
        }
        $groupId = $payload['permission_group_id'];
        if ($groupId === null || $groupId === '') {
            return null;
        }
        $groupId = filter_var($groupId, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
        if (!is_int($groupId) || !$groups->exists($groupId)) {
            throw new BridgeRequestException('Nieprawidłowa grupa uprawnień.');
        }
        return $groupId;
    }

    /**
     * Guest flag implied by a group; privileged roles may not join the guest group, because the flag would silently
     * strip their administrative rights.
     */
    private function guardGuestGroup(PermissionGroups $groups, ?int $groupId, string $role): bool
    {
        $isGuest = $groupId !== null && $groups->slugOf($groupId) === PermissionGroups::GUEST_SLUG;
        if ($isGuest && in_array($role, ['admin', 'super_admin'], true)) {
            throw new BridgeRequestException('Administrator nie może należeć do grupy gości.');
        }
        return $isGuest;
    }

    /** May this operator act on that account's security (reset its 2FA)? */
    public function assertManageableUser(Identity $identity, int $userId): void
    {
        Access::assertAdmin($identity);
        $statement = $this->database->prepare('SELECT role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $role = $statement->fetchColumn();
        if (!is_string($role)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // Never one's own: the account page takes the second factor off with the password and a code, and the panel
        // must not be the way round both — a borrowed administrator session would need neither.
        if ($userId === $identity->userId) {
            throw new BridgeRequestException(
                'Własną weryfikację dwuetapową wyłącza się w zakładce „Moje konto” — hasłem i kodem.'
            );
        }
        if (in_array($role, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
    }

    /**
     * Delete an account with everything that is its own.
     *
     * @param array<string, mixed> $payload
     * @return array<string, mixed>
     */
    public function deleteUser(Identity $identity, array $payload, ?callable $forgetMail = null): array
    {
        Access::assertAdmin($identity);
        $userId = Input::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare('SELECT id, username, email, role FROM users WHERE id = :id LIMIT 1');
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        if ($userId === $identity->userId) {
            throw new BridgeRequestException('Własnego konta nie można usunąć.');
        }
        if (in_array((string) $target['role'], ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $username = (string) $target['username'];
        $counts = $this->accountFootprint($userId);
        if (($payload['dry_run'] ?? false) === true) {
            return ['success' => true, 'username' => $username, 'removes' => $counts];
        }
        $typed = $payload['confirm_username'] ?? null;
        if (!is_string($typed) || !hash_equals($username, trim($typed))) {
            throw new BridgeRequestException('Wpisz nazwę konta, aby potwierdzić usunięcie.');
        }
        $this->database->beginTransaction();
        try {
            // A guest link names its target by kind and id, with no key to follow:
            // the links to this account's playlists go before the playlists do.
            $this->database->prepare(
                "DELETE gl FROM guest_links gl
                   INNER JOIN user_collections uc ON uc.id = gl.target_id
                  WHERE gl.target_kind = 'collection' AND uc.user_id = :user_id"
            )->execute(['user_id' => $userId]);
            // Counters kept under a subject string or the account's name.
            $this->database->prepare('DELETE FROM stepup_counters WHERE subject = :subject')
                ->execute(['subject' => 'u:' . $userId]);
            $this->database->prepare('DELETE FROM stepup_subjects WHERE subject = :subject OR user_id = :user_id')
                ->execute(['subject' => 'u:' . $userId, 'user_id' => $userId]);
            $this->database->prepare('DELETE FROM auth_attempts WHERE identifier IN (:username, :user_key, :email)')
                ->execute(['username' => $username, 'user_key' => 'user:' . $userId, 'email' => (string) $target['email']]);
            // Everything else that is the account's own follows it by its keys.
            $this->database->prepare('DELETE FROM users WHERE id = :user_id')->execute(['user_id' => $userId]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        if ($forgetMail !== null && is_string($target['email']) && $target['email'] !== '') {
            $forgetMail($target['email']);
        }
        $this->trail->audit($identity->userId, 'user.delete', 'user', (string) $userId, [
            'username' => $username,
            'removed' => $counts,
        ]);
        return ['success' => true, 'username' => $username, 'removed' => $counts];
    }

    /**
     * What deleting an account takes with it, counted — the numbers the panel shows before the name is typed and the
     * audit trail keeps after.
     *
     * @return array<string, int>
     */
    private function accountFootprint(int $userId): array
    {
        $statement = $this->database->prepare(
            'SELECT
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :ratings_user AND rating IS NOT NULL) AS ratings,
               (SELECT COUNT(*) FROM user_ratings WHERE user_id = :favorites_user AND favorite = 1) AS favorites,
               (SELECT COUNT(*) FROM user_collections WHERE user_id = :collections_user) AS collections,
               (SELECT COUNT(*) FROM user_collection_ratings WHERE user_id = :votes_user) AS collection_votes,
               (SELECT COUNT(*) FROM playback_stats WHERE user_id = :history_user) AS history,
               (SELECT COUNT(*) FROM guest_links WHERE created_by = :links_user) AS guest_links,
               (SELECT COUNT(*) FROM user_sessions WHERE user_id = :sessions_user) AS sessions'
        );
        $statement->execute([
            'ratings_user' => $userId,
            'favorites_user' => $userId,
            'collections_user' => $userId,
            'votes_user' => $userId,
            'history_user' => $userId,
            'links_user' => $userId,
            'sessions_user' => $userId,
        ]);
        $row = $statement->fetch(PDO::FETCH_ASSOC) ?: [];
        $counts = [];
        foreach (['ratings', 'favorites', 'collections', 'collection_votes', 'history', 'guest_links', 'sessions'] as $key) {
            $counts[$key] = (int) ($row[$key] ?? 0);
        }
        return $counts;
    }

    /**
     * Open a pending account by hand, from the panel.
     *
     * @param array<string, mixed> $payload
     */
    public function activateUser(Identity $identity, array $payload): array
    {
        Access::assertAdmin($identity);
        $userId = Input::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare(
            'SELECT id, role, email_verified_at, disabled_at FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // The same rule updateUser() keeps: a privileged account answers to a super_admin only.
        if (in_array((string) $target['role'], ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $this->database->beginTransaction();
        try {
            // The operator vouching for an account is also the one way back
            // from "disabled": the block is lifted here, never by a mailed link.
            $this->database->prepare(
                'UPDATE users SET is_active = 1, disabled_at = NULL,
                        email_verified_at = COALESCE(email_verified_at, CURRENT_TIMESTAMP(6))
                 WHERE id = :id'
            )->execute(['id' => $userId]);
            $this->database->prepare(
                'UPDATE user_activation_tokens SET consumed_at = CURRENT_TIMESTAMP(6)
                 WHERE user_id = :id AND purpose = :purpose AND consumed_at IS NULL'
            )->execute(['id' => $userId, 'purpose' => 'activation']);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        $this->trail->audit($identity->userId, 'user.activate', 'user', (string) $userId, [
            'was_pending' => $target['email_verified_at'] === null,
            'was_disabled' => $target['disabled_at'] !== null,
        ]);
        return ['success' => true];
    }

    /**
     * @param array<string, mixed> $payload
     * @param (callable(): void)|null $beforeAccess called before a change of the role or the password
     */
    public function updateUser(Identity $identity, array $payload, ?callable $beforeAccess = null): array
    {
        Access::assertAdmin($identity);
        $userId = Input::positiveId($payload['user_id'] ?? null);
        $statement = $this->database->prepare(
            'SELECT id, role, permission_group_id, is_active, disabled_at, email, email_verified_at
               FROM users WHERE id = :id LIMIT 1'
        );
        $statement->execute(['id' => $userId]);
        $target = $statement->fetch(PDO::FETCH_ASSOC);
        if (!is_array($target)) {
            throw new CatalogItemNotFoundException('Użytkownik nie istnieje.');
        }
        // Any privileged account may only be edited by a super_admin.
        $currentRole = (string) ($target['role'] ?? 'user');
        if (in_array($currentRole, ['admin', 'super_admin'], true) && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może modyfikować konta administratorów.');
        }
        $role = Input::role($payload['role'] ?? $currentRole);
        // Enforce the super_admin requirement only when the role actually
        // changes, so a non-super admin can still save unrelated edits.
        if ($role !== $currentRole && $identity->role !== 'super_admin') {
            throw new BridgeAuthorizationException('Tylko superadministrator może zmieniać role administratorów.');
        }
        // Nobody changes their own role: a superadministrator demoting themselves by a slip of the select could leave
        // the installation with none, and only the database could make another.
        if ($userId === $identity->userId && $role !== $currentRole) {
            throw new BridgeRequestException('Własnej roli nie można zmienić — robi to inny superadministrator.');
        }
        [$active, $disabled] = self::requestedAccountState($target, $payload);
        if ($userId === $identity->userId && ($disabled || !$active)) {
            throw new BridgeRequestException('Nie można wyłączyć własnego konta.');
        }
        $newlyDisabled = $disabled && $target['disabled_at'] === null;
        $password = $payload['password'] ?? null;
        if ($password !== null) {
            // One's own password changes on the account page, which asks for
            // the current one; here a borrowed session would set it unasked.
            if ($userId === $identity->userId) {
                throw new BridgeRequestException('Własne hasło zmienia się w zakładce „Moje konto” — z podaniem obecnego.');
            }
            $password = Input::password($password);
            $passwordConfirm = $payload['password_confirm'] ?? null;
            if (!is_string($passwordConfirm) || !hash_equals($password, $passwordConfirm)) {
                throw new BridgeRequestException('Hasła nie są identyczne.');
            }
        }
        if ($beforeAccess !== null && ($password !== null || $role !== $currentRole)) {
            $beforeAccess();
        }
        $groups = new PermissionGroups($this->database);
        // Absent leaves the assignment alone; an explicit null puts the account
        // back into the system user group. The guest flag always mirrors the group.
        $currentGroupId = $target['permission_group_id'] === null ? null : (int) $target['permission_group_id'];
        $groupId = $this->requestedGroupId($groups, $payload, $currentGroupId)
            ?? $groups->systemGroupId(PermissionGroups::USER_SLUG);
        $guest = $this->guardGuestGroup($groups, $groupId, $role);
        $sql = 'UPDATE users SET role = :role, is_active = :active, is_guest = :guest,
                permission_group_id = :permission_group_id,
                disabled_at = IF(:disabled = 1, COALESCE(disabled_at, CURRENT_TIMESTAMP(6)), NULL)';
        $params = [
            'role' => $role,
            'active' => (int) $active,
            'guest' => (int) $guest,
            'permission_group_id' => $groupId,
            'disabled' => (int) $disabled,
            'id' => $userId,
        ];
        if ($password !== null) {
            $sql .= ', password_hash = :password_hash';
            $params['password_hash'] = password_hash($password, PASSWORD_DEFAULT);
        }
        $sql .= ' WHERE id = :id';
        $this->database->beginTransaction();
        try {
            $this->database->prepare($sql)->execute($params);
            if ($password !== null || $newlyDisabled) {
                AccountGateway::voidMailedLinks($this->database, $userId);
                $this->database->prepare(
                    'UPDATE user_sessions SET revoked_at = CURRENT_TIMESTAMP(6), revoked_by = :actor
                      WHERE user_id = :user AND revoked_at IS NULL'
                )->execute(['actor' => $identity->userId, 'user' => $userId]);
            }
            $this->trail->audit($identity->userId, 'user.update', 'user', (string) $userId, [
                'role' => $role, 'is_active' => $active, 'disabled' => $disabled, 'permission_group_id' => $groupId,
                'password_changed' => $password !== null,
            ]);
            $this->database->commit();
        } catch (\Throwable $error) {
            $this->database->rollBack();
            throw $error;
        }
        return ['success' => true, 'is_active' => $active, 'disabled' => $disabled];
    }

    /**
     * What the operator's save asks the account to become: [is_active, disabled].
     *
     * @param array<string, mixed> $target
     * @param array<string, mixed> $payload
     * @return array{0: bool, 1: bool}
     */
    private static function requestedAccountState(array $target, array $payload): array
    {
        $active = $payload['is_active'] ?? null;
        $disable = $payload['disabled'] ?? null;
        if (($active !== null && !is_bool($active)) || ($disable !== null && !is_bool($disable))) {
            throw new BridgeRequestException();
        }
        $wasDisabled = $target['disabled_at'] !== null;
        $wasActive = (int) $target['is_active'] === 1;
        if ($disable === true || ($active === false && $wasActive)) {
            return [false, true];
        }
        if ($wasDisabled && ($disable === false || $active === true)) {
            $confirmed = $target['email_verified_at'] !== null || $target['email'] === null;
            return [$confirmed, false];
        }
        if ($wasDisabled) {
            return [false, true];
        }
        return [$active === true ? true : $wasActive, false];
    }
}
