# Working on the code

For somebody who wants to change the program. `ARCHITECTURE.md` describes the system, `FRONTEND.md` the pages, and `RELEASE.md` how a
version is released.

## Getting ready

Python 3.11 to 3.14, PHP 8.1 or newer (`pdo_mysql`, `openssl`, `mbstring`, `curl`, `xmlreader`), Node 20.19 or 22.12 and newer, FFmpeg, and
an empty MariaDB or MySQL for the tests.

```bash
git clone https://github.com/TryHackX/media-server.git
cd media-server
python scripts/install.py --dev --build-frontend --music-root PATH --movies-root PATH
```

`--dev` adds the test tools to `.venv`. To run the service in a window: `scripts/start-windows.bat` or `.venv/bin/media-server serve`.

## Checking a change

```bash
python scripts/check.py            # everything CI does
python scripts/check.py --fast     # without the slow tests of the installers, for every day
python scripts/check.py --audit    # known holes in the dependencies too
python scripts/check.py --list     # names of the steps; one step: --only ruff
```

One file of tests: `python -m pytest tests/test_app.py`. The page's own tests: `npm test` in `frontend/`.

### A database for the tests

The tests of accounts, rights, libraries and playlists need a real database. Without a port they are skipped: the tests do not guess which
database they may use.

| Variable | Meaning |
|---|---|
| `MEDIA_SERVER_TEST_DB_PORT` | the port of the database server; without it the database tests are skipped |
| `MEDIA_SERVER_TEST_DB_HOST`, `_USER`, `_PASSWORD` | by default `127.0.0.1`, `root` and no password |
| `MEDIA_SERVER_TEST_DB_NAME` | by default `media_server_test`; the name has to end with `_test` |
| `MEDIA_SERVER_TEST_DB_REQUIRED=1` | a missing database is an error, as in CI |

The tests make this one database out of the migrations, empty it before every test and drop it at the end. **Never point them at a server
with a real library.** Two runs at once need two names.

### Tests that have to be switched on

- `--browser` runs the tests in a real Chrome, on the built page. Needed before a change of looks or of the visualizers. The tests of the
  music's reserve count bytes in Firefox and WebKit too, if they are there: `python -m playwright install firefox webkit`.
- The tests of the Debian installer run on an imagined system: `tests/debian_stubs/system-command.sh` stands in for `apt-get`, `systemctl`
  and the like. Whether a real Debian agrees, only an installation on one can tell.
- The tests of the Windows wizard replace services, the Task Scheduler, Apache and the firewall with stand-ins. None of them changes the
  computer.

## Rules

- **A migration only adds.** A new file in `migrations/` gets the next number and one sentence saying what it is for. A released migration is
  never changed, because its checksum is stored in people's databases. A column goes only in a release after the one that stopped using it.
- **Every fix has a test** that fails without it.
- **Dependencies** are pinned. Python: `python scripts/lock-deps.py --upgrade-package NAME`. The page: `package-lock.json`.
- **Texts for people** are in Polish and English. The page has its dictionaries (`FRONTEND.md`), the installers have files in
  `installer/lang/` and `installer/debian/lang/`, the commands and scripts have both sentences side by side in the code (`say()` in
  `src/media_server/texts.py` and in `scripts/release-debian.sh`), and the tests say when something is missing.
- **Secrets** never go into the repository; the `secrets` step of `scripts/check.py` watches over it. The private configuration and
  `frontend/vendor/` are outside git.
- **The documents say what is true now,** in English. History is in `CHANGELOG.md` and in git. `tests/test_docs.py` checks the links, the names
  of files and the options of commands.
