# The PHP bridge

Everything the page asks for, except the files themselves: signing in, the library, collections, the panel and tickets. `stage/bridge.php` is
the only way in (`/media-next-api?action=…`), and `stage/digest.php` sends the summary of new things on a schedule. `docs/ARCHITECTURE.md`
describes the whole.

| File | What it does |
|---|---|
| `AccountGateway.php` | signing in, signing up, activation, changes of password and address |
| `SessionStore.php`, `LegacySessionBridge.php`, `LegacyIdentity.php` | the session, the check of the account on every request, who somebody is |
| `CaptchaGuard.php`, `ProofOfWork.php`, `StepUpGuard.php` | challenges, the built-in one, pauses and blocks |
| `Totp.php`, `TwoFactor.php` | two-step verification |
| `TrustedProxy.php` | a visitor's real address behind a proxy |
| `PermissionGroups.php` | groups, rights and limits |
| `LibraryBrowser.php`, `EpisodeOrder.php` | the library's lists, search, the order of episodes |
| `HomeShelves.php` | the start page |
| `CatalogActions.php` | ratings, collections, history, the queues of devices, profiles, sessions and the panel |
| `GuestLinks.php` | guest links |
| `PlaylistImporter.php`, `PlaylistParser.php` | importing playlists |
| `LibraryDigest.php`, `Mailer.php` | the summary of new things; mail sent, or written to a file |
| `CatalogTransferGateway.php`, `TransferToken.php` | the check of rights and the ticket for a file |
| `BridgeConfigLoader.php`, `Database.php`, `BridgeTime.php`, `BridgeException.php` | configuration, the database connection, times in answers, errors |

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
`thumb` or `compat`. The long ticket of an archive goes to the service as a form, `POST /media-transfer/v1/archives`.
