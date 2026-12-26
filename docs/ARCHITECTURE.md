# Architecture

One program in three processes: PHP keeps sessions, accounts and the short API, Python sends files and runs FFmpeg, and TypeScript draws the
page. They share one configuration (`config/config.local.toml`), one database and one set of migrations.

```text
Browser
  ├─ page and short API  ──> Apache ──> PHP bridge (/media-next-api) ──> database
  └─ film, music, ZIP    ──> Apache (/media-transfer) ──> the Python service on 127.0.0.1:8765
                                                            └─ FFmpeg ──> cache in runtime/
```

Other documents: the page in `FRONTEND.md`, scanning in `CATALOG-WORKER.md`, subtitles in `SUBTITLES.md`, tests in `DEVELOPMENT.md`,
security in `SECURITY.md`.

## Media files are only read

**Nothing in this program writes to a media file.** The same library may be shared as torrents, and one changed byte or file time would break
that. Therefore:

- corrected tags, genres and years live in the database, and reading joins them with the tags of the file;
- covers, subtitles and converted music are made in `runtime/`, never beside the original;
- the fingerprint of a file reads 64 KiB from its beginning and its end.

## Processes

1. **The PHP bridge** (`integrations/php/`): signing in, the library, collections, ratings, the panel and tickets for files. It knows no
   system paths outside the configuration and sends no bytes of files.
2. **The service** (`src/media_server/app.py` puts it together; the routes are in `routes_files.py`, `routes_compat.py` and `routes_jobs.py`,
   the places in `slots.py`, the check of tickets in `grants.py`): files with ranges, ZIP archives, thumbnails, subtitles and compatibility
   mode. It listens on this computer only and gives nothing without a ticket.
3. **Jobs** (`maintenance.py` and the commands in `COMMANDS.md`): scanning, reading files, genres of films, cleaning the cache, forgetting
   old traces of sign-ins. The system's scheduler starts them, or a command, or the panel.

Python reads the configuration with `tomllib`, PHP with a parser of its own that takes comments, tables, strings, numbers and booleans. What
it does not know, it refuses.

## Tickets for files

The browser gives the number of an item. The bridge checks the rights and issues a ticket: AES-256-GCM, prefix `v1.`, context
`tryhackx-media-transfer:v1`. In it are the files (source and relative path), a name, a purpose, the number of the account and the limits of
its group.

- **The purpose** opens only its own routes: `download`, `play`, `thumb` or `compat`. A ticket without one is refused.
- **Lifetime** depends on the purpose: a film 6 hours, because one ticket lasts the whole showing, a track twice its length and 15 minutes
  more (6 hours at most), a download 5 minutes. The longest times are fixed, and the same in `security.py` and `TransferToken.php`.
- **A large archive** has only the number of a list kept in the database, its digest and the count of items. This is the only read of the
  database while sending.
- **The path** is resolved and has to lie inside the source. A link that leads outside is refused. The scanner does not follow links at all.

## Sending

- A file goes in pieces, one byte range per request. `If-Range` keeps two versions of a file from being glued together.
- A ZIP is made on the way, without compression and without a temporary file. When a file is missing, or goes missing meanwhile, the archive
  goes on, and its name is written to `_MISSING-FILES.txt` inside.
- **A broken download** can be finished by the browser for 12 hours after the ticket ran out (`RESUME_SECONDS`), as long as the file is the
  same.
- **A refusal** is a sentence and not the end of the page: the page asks with `HEAD` first, and whoever opens the address directly reads one
  sentence from `refusals.py`.
- **Every source has threads of its own** (`disks.py`). A disk that is silent holds up only itself; after 25 s the answer is `503`.
- Sending, compatibility mode, thumbnails, subtitles for a viewer and subtitles made in the background each have a limit. One account never
  takes every place, downloads leave two for those who watch, and guests of all links count as one account.
- **The speed of downloads** (`pace.py`) is limited only when the panel says so. The bridge seals the limit into the ticket, because the service sees
  neither the settings nor where the visitor is; at home there is none. While anybody watches or listens, limited downloads keep to a half.
- **Music goes out at the pace it is heard** (`reserve.py`). The player says how many seconds it wants ahead and how long the recording is
  (`?reserve=180&length=10801&playing=1`), and `POST /v1/reserve/<ticket>` tells the service when it pauses, jumps or runs dry. The answer
  covers the whole file, like any other, but at first only the reserve is sent (50 MB at most, a cover in front of the music not counted), and
  then a portion at a time as the music plays. Between the portions the answer gives its place back. Without `reserve` a file goes out at once.
  Answers cut to a few megabytes would be simpler, but WebKit on Linux takes the end of such an answer for the end of the recording, and
  WebKit on Windows asks for the next one only when the music has stopped.
- **Compatibility mode** (`compatible_stream.py`) is FFmpeg sending a film in pieces, in a format the browser knows. A separate observer clears away a
  stream that was left.
- **Music the browser does not know** (`audio.py`) is converted once to AAC and kept up to the size set. A download is always the original.
- **A thumbnail** has the digest of the path, of the place of the frame and of the file's size and time in its name, so a replaced film gets a
  new one. An image larger than 300 KB gets a smaller copy.
- **The address of a thumbnail** stays the same for a whole day (UTC), so a browser fetches each picture once: the ticket begins with the day and
  its nonce comes from its contents. Every other ticket is new each time.
- **Cleaning** (`cacheprune.py`) works out the names every file of the library would have and takes the rest for unneeded. It deletes only
  with `--apply`, only what is older than a week, and never more than half without `--allow-mass-delete`.

## Accounts and protection

The bridge enforces everything; the page only shows the challenge. Code: `AccountGateway.php`, `SessionStore.php`, `StepUpGuard.php`,
`CaptchaGuard.php`, `ProofOfWork.php`, `Totp.php`, `TwoFactor.php`, `DeviceLogins.php`, `TrustedProxy.php`.

- **The session** has a folder of its own. `user_sessions.last_seen_at` decides: a session ends after 14 days without use, and with “This is
  not my device” it goes with the browser. Each has to carry the mark of the account it was made for.
- **Sign-in limits** are per address, per account and per device. An attempt is counted before it is checked, and taken back only after a
  right answer.
- **Step-up:** whoever asks too often gets a challenge (`428`), then a pause (`429`), and in the end a block. The thresholds are in the panel.
  Before signing in the address and the device count, after it only the account, because a whole house has one address. An IPv6 address
  counts as its `/64` network. The database holds only its digest, made with the server's key.
- **Challenges:** reCAPTCHA, hCaptcha and Turnstile work on the sign-in page only. In the application the built-in challenge asks, because its
  policy lets no foreign scripts in. It also stands in for a provider that does not answer.
- **Two-step verification:** codes every 30 s, a used one does not work again, 10 recovery codes. The secret is encrypted with a key derived
  from `transfer_key`.
- **Signing in with a phone:** a television shows a code for 5 minutes, and a member of the house who is signed in confirms it on their own
  device. Only the browser that asked for the code gets the session. An administrator gives the password as well.
- **The password once more** (`403 confirm_password`) before anything that gives lasting access or concerns security. The consent lasts 10
  minutes.
- **An account of the “Guests” group is shared,** and cannot change its password, address or verification.
- **An owner's own packs** (presets, textures, ports) go only to somebody signed in: Apache compares a cookie with the file
  `runtime/sessions/packs-key`.
- **The log for fail2ban:** one line `tryhackx-auth event=…` for each refusal; Apache adds the address.

## Rights

The group is the only source of rights (`PermissionGroups.php`): what an account sees, what it may download, rate, share and edit, and how
many streams and downloads it has in the set window. Administrators are not limited.

- Every action of the bridge is a line in one table (`Actions.php`): how it is asked for, who may, how it is paced and what answers it.
- What belongs to a library, and from when a file counts as begun (2%) and as finished (95%), stands in one place, `LibraryRules.php`.
- Access to an item is decided by **the kind of its source** (`music`, `movies`, `mixed`), by the same rule in every action of the bridge
  (`PermissionGroups::opensSource`).
- A download is reserved with the account's row locked, and only after the ticket is made, so a failed request does not use up the limit.
- **A guest link** acts as its author, and checks the author's rights on every visit. Its key stands after the `#` in the address, so no log
  records it. Who knows the password of a link gets a pass to show with every file; twenty wrong ones in a row close the link.
- **A link that sets a password** works once: for 7 days when an administrator made it, for 30 minutes when it came by mail. Using it signs
  everybody out of the account and leaves two-factor sign-in as it was.
- **A change somebody else could have made** (the password, the address, the second factor, an administrator's rights) is told to the owner by mail.
  `AccountAlerts::watch()` compares the account before with the account after, so it is right whatever way led to the change. A new way to change
  one of them has to go through it. A letter that does not go out never undoes the change.
- **Deleting an account** takes everything that belongs to it. General play counts, corrections of the catalogue without a signature and
  entries of the log without an author stay. Switching an account off deletes nothing.

## The state of the server

`GET ?action=admin_health` (`ServerHealth.php`) gives the panel a row for everything that can stop without anybody noticing. What only the
service can see it is asked for (`POST /v1/stats/health`), and the run at night leaves a word about itself in `app_settings` (`maintenance_last`).
What cannot be checked is said to be not known, never to be all right. `stage/digest.php`, which the schedule starts every day, writes to the
administrators about what has been wrong for a day, once, and again when it is over (`health_state`).

## The database

MySQL or MariaDB, InnoDB, `utf8mb4`. The files in `migrations/` describe the tables, with a sentence at the top of each.

- Migrations are numbered, with checksums in `schema_migrations`. An interrupted one goes on from its next statement.
- **A new migration only adds.** A column goes only in a release after the program that stopped using it, so going back to an older program
  does not need an older database.
- The program's account reads and writes data. Tables are changed by a separate account or by the database's administrator.
- PHP and the database may have different time zones, so dates are compared in SQL. Every time in an answer has a twin, `<name>_iso`, in UTC.

## The start page

`GET ?action=home` (`HomeShelves.php`) returns all shelves at once. Each first picks the numbers of its items through the narrowest index, and
the files are read once, together. A draw goes from a seed, without `ORDER BY RAND()`: the same seed gives the same cards. What is common to
everybody is kept in `bridge_cache` until the next scan ends, for 5 minutes at most.

## Decided on purpose

Things that look like a mistake or a gap and are a choice.

- **The sign-in limit can stop the owner's new device.** After 20 wrong attempts in 15 minutes from unknown devices, an account takes only
  those it has already been used on. That way strangers cannot shut the owner out.
- **The built-in challenge does not tell a person from a script.** It only makes everybody pay with processor time.
- **The step-up counters are not transactional.** They measure a pace and are not a ledger. The ledger is the group's download limit.
- **Signing up without activation says outright that a name is taken,** because signing in would show it anyway. With activation every answer
  is the same.
- **Sending a link again always takes 1.2 s,** so that the time does not tell whether an account exists.
- **A closed session ends at its next request,** because the database holds only the digest of its identifier.
- **A guest link shows the first 500 items,** but plays and downloads all of them. Links are switched off at first.
- **Taking a queue over stops only the device that is playing.** The mark lasts 2 minutes.
- **A queue and a list are one query in one order** (`itemOrderSql`), also when drawn from a seed.
- **The download limit counts downloads, not files.** An archive of a hundred files is one download.
- **“Send now” sends the summary for 20 seconds at most** and says how many accounts it did not reach. The schedule does the rest.
- **The date something was added follows a file only within one source.**
- **Statistics have a gap after every restart of the service.** An invented minute would look the same as a real one.
- **The theme belongs to the account, not to the device.** The browser keeps only a copy to start with.
- **On a phone the player always starts small,** because an open one covers the page.
- **A card plays or opens wherever it is pressed.** For a finger the stars are in the “⋯” menu.
- **The year of a track is only a year,** even when the tag has a whole date.
- **`ffprobe`, not MediaInfo:** it gives the same values, and FFmpeg is needed anyway.
- **The global limits of PHP and Apache are left alone.** Only the route of files has a time limit of its own.
