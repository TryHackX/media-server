# The PHP bridge

Everything the page asks for, except the files themselves: signing in, the library, collections, the panel and tickets. `stage/bridge.php` is
the only way in (`/media-next-api?action=…`), and `stage/digest.php` sends the summary of new things on a schedule. `docs/ARCHITECTURE.md`
describes the whole.

| File | What it does |
|---|---|
| `AccountGateway.php` | signing in, signing up, activation, changes of password and address |
| `AccountMail.php`, `AccountAlerts.php`, `Mailer.php`, `LibraryDigest.php` | the letters, those about a change of an account, sending them or writing them to a file, the summary of new things |
| `Actions.php`, `Bridge.php` | the table of every action (how it is asked for, who may, what answers it), and the order in which that is checked |
| `Context.php`, `Gate.php`, `Request.php`, `Response.php` | what an action works with, pacing and the proof that a person is there, the fields of a request, the answer |
| `SignInActions.php`, `AccountActions.php`, `LibraryActions.php`, `PlaylistActions.php`, `TransferActions.php`, `GuestActions.php`, `AdminActions.php`, `HealthActions.php` | what answers each action |
| `SessionStore.php`, `SessionBridge.php`, `Identity.php`, `Sessions.php`, `DeviceLogins.php` | the session, the check of the account on every request, who somebody is, the list of open sessions, a television signed in with a phone |
| `CaptchaGuard.php`, `ProofOfWork.php`, `StepUpGuard.php` | challenges, the built-in one, pauses and blocks |
| `Totp.php`, `TwoFactor.php` | two-step verification |
| `TrustedProxy.php` | a visitor's real address behind a proxy |
| `PermissionGroups.php`, `Access.php`, `UserAdmin.php` | groups, rights and limits, asking about them, accounts in the panel |
| `LibraryBrowser.php`, `LibraryFolders.php`, `LibrarySearch.php`, `LibraryFilters.php`, `LibraryRules.php`, `MediaItem.php` | the library's lists: folders, search, filters, what belongs to a library, how a file is drawn |
| `PlayQueue.php`, `NextUp.php`, `EpisodeOrder.php`, `ArchiveSelection.php` | what plays from a folder, what comes after a film, the order of episodes, what goes into an archive |
| `HomeShelves.php`, `HomePicks.php`, `RandomDraw.php`, `HomeCards.php`, `HomeDismissals.php` | the start page |
| `PlaybackActions.php`, `PlaybackQueues.php`, `TrackChoices.php`, `SubtitleShifts.php`, `Visualizers.php` | ratings and progress, the queues of devices, chosen sound and subtitles, how far they are moved, presets |
| `Collections.php`, `CollectionRules.php`, `CollectionExport.php` | playlists, the rules of a smart one, files to take elsewhere |
| `ArtworkAndTags.php`, `TitleReview.php`, `IndexingStatus.php`, `ServerHealth.php`, `MediaService.php` | corrections of descriptions, uncertain films, the state of the reading and of the server, jobs handed to the service |
| `Profiles.php`, `Preferences.php`, `AppSettings.php`, `AuditLog.php` | profiles, an account's own settings, the settings of the installation, the log of who did what |
| `GuestLinks.php` | guest links |
| `PlaylistImporter.php`, `PlaylistParser.php` | importing playlists |
| `CatalogTransferGateway.php`, `TransferToken.php` | the check of rights and the ticket for a file |
| `BridgeConfigLoader.php`, `Database.php`, `BridgeTime.php`, `BridgeCache.php`, `Input.php`, `Encoding.php`, `BridgeException.php` | configuration, the database connection, times in answers, remembered answers, checks of values, errors |

A class is loaded by its name (`autoload.php`): one file, one class. A new action is a line in `Actions.php` and a function; the tests ask it as
five kinds of account (`tests/test_bridge_permissions.py`).

## Configuration

`TRYHACKX_BRIDGE_CONFIG` names the same `config.local.toml` that Python reads. The parser takes comments, tables, strings, numbers and
booleans, and refuses arrays, inline tables and strings over several lines. `stage/config.example.php` is the same configuration as a PHP
file. `TRYHACKX_BRIDGE_ALLOW_HTTP_LOCAL=1` allows plain HTTP from this computer only.

## A request

1. `GET ?action=auth_state` gives the state and the form token, and after signing in `GET ?action=session` gives the profile.
2. Everything that changes something is a `POST` with an `X-CSRF-Token` header and a JSON body.
3. An error has an HTTP status and a `message` for a person. `403` is a missing right, `422` a wrong value, `428` a challenge, and `429` a
   limit with `retry_after`.

A file begins with the number of an item, never with a path:

```text
POST ?action=file      {"media_item_id": 123, "inline": true}
POST ?action=archive   {"media_item_ids": [123, 456], "download_name": "chosen.zip"}
```

`CatalogTransferGateway` checks the rights (`can_download_file`, `can_download_selection`, `can_download_folder`, `can_download_library`,
`can_stream_compat`) and the limit of downloads in the set window, and `TransferToken` makes a ticket with a purpose: `download`, `play`,
`thumb`, `compat` or `subs`. The long ticket of an archive goes to the service as a form, `POST /media-transfer/v1/archives`.
