<?php

declare(strict_types=1);

namespace TryHackX\Media\Integration;

/** Every action of the bridge: how it is asked for, who may, and what answers. One that is not here does not exist. */
final class Actions
{
    public const ANYONE = 'anyone';
    public const ACCOUNT = 'account';
    /** An account that is somebody's own: not the shared guest account. */
    public const PERSON = 'person';
    public const ADMIN = 'admin';

    /**
     * [method, who, class, function] and what is not as usual:
     *
     * - `ladder`: `free` is not counted, `picture` neither, but a blocked account gets none, `silent` is counted and never
     *   answered with "prove you are a person", for the page could not show it or it is the way to prove it.
     * - `session`: `none` is asked without one (so without its token), `begins` one, `writes` to it.
     * - `bytes`: how much the body may hold.
     */
    public const TABLE = [
        'auth_state' => ['GET', self::ANYONE, SignInActions::class, 'state', 'ladder' => 'free', 'session' => 'begins'],
        'captcha_challenge' => ['GET', self::ANYONE, SignInActions::class, 'challenge', 'ladder' => 'silent'],
        'captcha_pass' => ['POST', self::ANYONE, SignInActions::class, 'pass', 'ladder' => 'silent', 'bytes' => 8192],
        'login' => ['POST', self::ANYONE, SignInActions::class, 'login', 'bytes' => 8192],
        'login_2fa' => ['POST', self::ANYONE, SignInActions::class, 'secondFactor', 'bytes' => 8192],
        'register' => ['POST', self::ANYONE, SignInActions::class, 'register', 'bytes' => 8192],
        'activate' => ['POST', self::ANYONE, SignInActions::class, 'activate', 'bytes' => 8192],
        'resend_activation' => ['POST', self::ANYONE, SignInActions::class, 'resendActivation', 'bytes' => 8192],
        'password_forgotten' => ['POST', self::ANYONE, SignInActions::class, 'forgottenPassword', 'bytes' => 8192],
        'password_link' => ['POST', self::ANYONE, SignInActions::class, 'passwordByLink', 'bytes' => 8192],
        'email_change_confirm' => ['POST', self::ANYONE, SignInActions::class, 'confirmEmail', 'bytes' => 8192],
        // A television shows a code and asks whether somebody has answered it; `device_login` is where they do.
        'device_code' => ['POST', self::ANYONE, SignInActions::class, 'askForDeviceCode', 'ladder' => 'silent', 'bytes' => 8192],
        'device_code_state' => ['POST', self::ANYONE, SignInActions::class, 'collectDeviceLogin', 'ladder' => 'silent', 'bytes' => 8192],
        // The token of a link goes in the body, because web servers write addresses down.
        'guest' => ['POST', self::ANYONE, GuestActions::class, 'open', 'ladder' => 'silent', 'session' => 'none', 'bytes' => 4096],
        'guest_file' => ['POST', self::ANYONE, GuestActions::class, 'file', 'ladder' => 'silent', 'session' => 'none', 'bytes' => 4096],
        'health' => ['GET', self::ANYONE, HealthActions::class, 'check', 'ladder' => 'silent', 'session' => 'none'],

        'session' => ['GET', self::ACCOUNT, AccountActions::class, 'session', 'ladder' => 'free'],
        'confirm_password' => ['POST', self::ACCOUNT, AccountActions::class, 'confirmPassword', 'session' => 'writes', 'bytes' => 8192],
        'logout' => ['POST', self::ACCOUNT, AccountActions::class, 'logout', 'ladder' => 'free', 'session' => 'writes'],
        'account' => ['GET', self::ACCOUNT, AccountActions::class, 'profile'],
        'account_entries' => ['GET', self::ACCOUNT, AccountActions::class, 'entries'],
        'profile_search' => ['GET', self::ACCOUNT, AccountActions::class, 'search'],
        'profile_visibility' => ['POST', self::ACCOUNT, AccountActions::class, 'visibility'],
        'account_preferences' => ['POST', self::ACCOUNT, AccountActions::class, 'preferences'],
        'account_password' => ['POST', self::PERSON, AccountActions::class, 'password'],
        'account_email_request' => ['POST', self::PERSON, AccountActions::class, 'email'],
        'twofa' => ['GET', self::ACCOUNT, AccountActions::class, 'secondFactor'],
        'twofa_begin' => ['POST', self::PERSON, AccountActions::class, 'beginSecondFactor'],
        'twofa_confirm' => ['POST', self::PERSON, AccountActions::class, 'confirmSecondFactor'],
        'twofa_disable' => ['POST', self::PERSON, AccountActions::class, 'disableSecondFactor'],
        'twofa_recovery' => ['POST', self::PERSON, AccountActions::class, 'newRecoveryCodes'],
        'sessions' => ['GET', self::ACCOUNT, AccountActions::class, 'sessions'],
        'session_revoke' => ['POST', self::ACCOUNT, AccountActions::class, 'revokeSessions'],
        'device_login' => ['POST', self::ACCOUNT, AccountActions::class, 'answerDevice'],
        'digest' => ['GET', self::ACCOUNT, AccountActions::class, 'digest'],
        'digest_subscribe' => ['POST', self::ACCOUNT, AccountActions::class, 'subscribe'],

        'home' => ['GET', self::ACCOUNT, LibraryActions::class, 'home'],
        'home_dismiss' => ['POST', self::ACCOUNT, LibraryActions::class, 'declineSuggestion'],
        'continue_dismiss' => ['POST', self::ACCOUNT, LibraryActions::class, 'leaveUnfinished'],
        'browse' => ['GET', self::ACCOUNT, LibraryActions::class, 'browse'],
        'item' => ['GET', self::ACCOUNT, LibraryActions::class, 'item'],
        'library_filters' => ['GET', self::ACCOUNT, LibraryActions::class, 'filters'],
        'queue' => ['GET', self::ACCOUNT, LibraryActions::class, 'queue'],
        'up_next' => ['GET', self::ACCOUNT, LibraryActions::class, 'upNext'],
        'preview' => ['GET', self::ACCOUNT, LibraryActions::class, 'preview', 'ladder' => 'picture'],
        'rating' => ['POST', self::ACCOUNT, LibraryActions::class, 'rate'],
        'playback' => ['POST', self::ACCOUNT, LibraryActions::class, 'played'],
        'favorites' => ['POST', self::ACCOUNT, LibraryActions::class, 'love'],
        'corrections' => ['POST', self::ACCOUNT, LibraryActions::class, 'correct'],
        'metadata' => ['POST', self::ACCOUNT, LibraryActions::class, 'describe'],
        'artwork' => ['POST', self::ACCOUNT, LibraryActions::class, 'cover', 'bytes' => 1000000],
        'subtitle_shift' => ['POST', self::ACCOUNT, LibraryActions::class, 'shiftSubtitles'],
        'track_choice' => ['POST', self::ACCOUNT, LibraryActions::class, 'chooseTracks'],
        'playback_queues' => ['GET', self::ACCOUNT, LibraryActions::class, 'devices'],
        'playback_queue_save' => ['POST', self::ACCOUNT, LibraryActions::class, 'saveDevice'],
        'playback_queue_forget' => ['POST', self::ACCOUNT, LibraryActions::class, 'forgetDevice'],
        'playback_queue_claim' => ['POST', self::ACCOUNT, LibraryActions::class, 'takeOverDevice'],
        'visualizer_favorites' => ['GET', self::ACCOUNT, LibraryActions::class, 'starredPresets'],
        'visualizer_favorites_save' => ['POST', self::ACCOUNT, LibraryActions::class, 'starPresets'],

        'collections' => ['GET', self::ACCOUNT, PlaylistActions::class, 'all'],
        'collection' => ['GET', self::ACCOUNT, PlaylistActions::class, 'page'],
        'collection_preview' => ['GET', self::ACCOUNT, PlaylistActions::class, 'preview', 'ladder' => 'picture'],
        'collection_count' => ['POST', self::ACCOUNT, PlaylistActions::class, 'count'],
        'collection_create' => ['POST', self::ACCOUNT, PlaylistActions::class, 'create'],
        'collection_update' => ['POST', self::ACCOUNT, PlaylistActions::class, 'update'],
        'collection_delete' => ['POST', self::ACCOUNT, PlaylistActions::class, 'delete'],
        'collection_share' => ['POST', self::ACCOUNT, PlaylistActions::class, 'share'],
        'collection_item' => ['POST', self::ACCOUNT, PlaylistActions::class, 'putItems'],
        'collection_move' => ['POST', self::ACCOUNT, PlaylistActions::class, 'moveItem'],
        'collection_rating' => ['POST', self::ACCOUNT, PlaylistActions::class, 'rate'],
        'collection_artwork' => ['POST', self::ACCOUNT, PlaylistActions::class, 'cover', 'bytes' => 1000000],
        'collection_export' => ['GET', self::ACCOUNT, PlaylistActions::class, 'export', 'ladder' => 'silent'],
        'ratings_export' => ['GET', self::ACCOUNT, PlaylistActions::class, 'exportRatings', 'ladder' => 'silent'],
        'imports' => ['GET', self::ACCOUNT, PlaylistActions::class, 'imports'],
        // Packed by the page: fifty thousand entries fit, and PHP and Apache take no more in one request.
        'import_start' => ['POST', self::ACCOUNT, PlaylistActions::class, 'startImport', 'bytes' => 3000000],
        'import_resolve' => ['POST', self::ACCOUNT, PlaylistActions::class, 'resolveImport'],
        'import_apply' => ['POST', self::ACCOUNT, PlaylistActions::class, 'applyImport'],
        'import_discard' => ['POST', self::ACCOUNT, PlaylistActions::class, 'discardImport'],

        'file' => ['POST', self::ACCOUNT, TransferActions::class, 'file'],
        'stereo' => ['POST', self::ACCOUNT, TransferActions::class, 'compatible'],
        'archive' => ['POST', self::ACCOUNT, TransferActions::class, 'chosen'],
        'search_archive' => ['POST', self::ACCOUNT, TransferActions::class, 'found'],
        'directory_archive' => ['POST', self::ACCOUNT, TransferActions::class, 'folder'],
        'collection_archive' => ['POST', self::ACCOUNT, TransferActions::class, 'playlist'],

        'guest_links' => ['GET', self::ACCOUNT, GuestActions::class, 'mine'],
        'guest_link_create' => ['POST', self::ACCOUNT, GuestActions::class, 'create'],
        'guest_link_revoke' => ['POST', self::ACCOUNT, GuestActions::class, 'revoke'],

        'admin' => ['GET', self::ADMIN, AdminActions::class, 'overview'],
        'admin_health' => ['GET', self::ADMIN, AdminActions::class, 'health'],
        'admin_backup' => ['POST', self::ADMIN, AdminActions::class, 'backup'],
        'admin_activity' => ['GET', self::ADMIN, AdminActions::class, 'activity'],
        'admin_guest_links' => ['GET', self::ADMIN, GuestActions::class, 'everybodys'],
        'admin_guest_link_revoke' => ['POST', self::ADMIN, GuestActions::class, 'close'],
        'admin_settings' => ['POST', self::ADMIN, AdminActions::class, 'settings'],
        'admin_user_create' => ['POST', self::ADMIN, AdminActions::class, 'createUser'],
        'admin_user_update' => ['POST', self::ADMIN, AdminActions::class, 'updateUser'],
        'admin_user_activate' => ['POST', self::ADMIN, AdminActions::class, 'activateUser'],
        'admin_user_delete' => ['POST', self::ADMIN, AdminActions::class, 'deleteUser'],
        'admin_user_resend_activation' => ['POST', self::ADMIN, AdminActions::class, 'resendActivation'],
        'admin_user_password_link' => ['POST', self::ADMIN, AdminActions::class, 'passwordLink'],
        'admin_user_twofa_reset' => ['POST', self::ADMIN, AdminActions::class, 'resetSecondFactor'],
        'admin_group_save' => ['POST', self::ADMIN, AdminActions::class, 'saveGroup'],
        'admin_group_delete' => ['POST', self::ADMIN, AdminActions::class, 'deleteGroup'],
        'admin_stepup_release' => ['POST', self::ADMIN, AdminActions::class, 'release'],
        'admin_indexing_status' => ['GET', self::ADMIN, AdminActions::class, 'indexingStatus'],
        'admin_duplicates' => ['GET', self::ADMIN, AdminActions::class, 'duplicates'],
        'admin_scan' => ['POST', self::ADMIN, AdminActions::class, 'scan'],
        'admin_metadata' => ['POST', self::ADMIN, AdminActions::class, 'readFiles'],
        'admin_metadata_retry' => ['POST', self::ADMIN, AdminActions::class, 'readFailedAgain'],
        'admin_subtitles' => ['POST', self::ADMIN, AdminActions::class, 'subtitles'],
        'admin_stats' => ['POST', self::ADMIN, AdminActions::class, 'statistics'],
        'admin_title_worker' => ['POST', self::ADMIN, AdminActions::class, 'lookTitlesUp'],
        'admin_title_folders' => ['GET', self::ADMIN, AdminActions::class, 'titleFolders'],
        'admin_title_folder_works' => ['GET', self::ADMIN, AdminActions::class, 'titleFolder'],
        'admin_title_folder_decide' => ['POST', self::ADMIN, AdminActions::class, 'decideTitleFolder'],
        'admin_title_lookups' => ['GET', self::ADMIN, AdminActions::class, 'titles'],
        'admin_title_lookup_decide' => ['POST', self::ADMIN, AdminActions::class, 'decideTitle'],
        'digest_send' => ['POST', self::ADMIN, AdminActions::class, 'sendDigest'],
    ];
}
