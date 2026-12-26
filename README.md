# TryHackX Media Server

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg) [![Donate: XMR · BTC · ETH](https://img.shields.io/badge/donate-XMR%20%C2%B7%20BTC%20%C2%B7%20ETH-f26822.svg)](#support-the-project)

A self-hosted server for your music and films: one catalogue, one account system and one web
interface that opens in any browser, at home or from anywhere through a VPS. It streams and
downloads, keeps a play queue, ratings, favourites, collections and history for every account, and
plays music with Winamp-style visualisations.

![The start page: a film to carry on with, both libraries and the first shelf](docs/images/home.webp)

The interface is in Polish and English (*My account → Settings*; a new account starts in Polish).
The installers speak both. The guides in `docs/` are in English.

## Support the project

TryHackX Media Server is free and open source under the MIT license, written and maintained in spare
time. If this project is useful to you, please consider a donation: it pays for the servers and
keeps new releases coming. Any amount helps. Thank you!

<table>
  <thead>
    <tr><th>Currency</th><th>Network</th></tr>
  </thead>
  <tbody>
    <tr><td><b>Monero</b> (XMR)</td><td>Monero</td></tr>
    <tr><td colspan="2"><code>45hvee4Jv7qeAm6SrBzXb9YVjb8DkHtFtFh7qkDMxS9zYX3NRi1dV27MtSdVC5X8T1YVoiG8XFiJkh4p9UncqWGxHi4tiwk</code></td></tr>
    <tr><td><b>Bitcoin</b> (BTC)</td><td>Bitcoin (on-chain)</td></tr>
    <tr><td colspan="2"><code>bc1qncavcek4kknpvykedxas8kxash9kdng990qed2</code></td></tr>
    <tr><td><b>Ethereum</b> (ETH)</td><td>Ethereum (mainnet)</td></tr>
    <tr><td colspan="2"><code>0xa3d38d5Cf202598dd782C611e9F43f342C967cF5</code></td></tr>
  </tbody>
</table>

Send each coin only over the network named beside it; a transfer made over a different network may
never arrive. The same addresses are on the home page of
[tracker.tryhackx.org](https://tracker.tryhackx.org/), so each one can be checked against a second
source before you send.

## What it does

- **Music**: a queue that survives closing the browser and can be taken over on another device,
  shuffle across folders or the whole library, ratings, favourites and collections. Only a few
  minutes are loaded ahead, so a long mix does not eat up a phone's data plan.

  ![A playlist playing in the music library, with its queue open](docs/images/music.webp)

- **Films**: they start where you stopped, with subtitles, a mini player and a compatibility mode
  (FFmpeg) for files the browser cannot play.

  ![A film resumed at the saved minute, with subtitles](docs/images/film.webp)

- **Phone and television**: on a phone it installs as an app. On a television the arrows of the
  remote move about the page, and a phone signs it in by scanning a code.

  ![The start page, the music library and the player on a phone](docs/images/phone.webp)

- **Downloads**: single files that resume where they stopped, and whole folders as a ZIP made on the
  fly, without a temporary file.
- **Visualisations**: Winamp AVS, MilkDrop, Geiss and others, with one search across every preset
  pack. [What a build includes](#what-the-interface-includes) is below.
- **Accounts**: an invitation by link, or sign-up with e-mail activation or approval by an
  administrator; two-factor sign-in; protection against password guessing (reCAPTCHA, hCaptcha,
  Turnstile or a built-in one); guest links to one folder, playlist, film or track, with an end date,
  a QR code and, if you like, a password.
- **Permission groups**: who sees which library, who may download, rate, share or edit tags, with
  limits on downloads and simultaneous streams.
- **Library**: a nightly scan finds new, changed and renamed files; ratings and history follow a file
  under its new name.
- **Operations**: a graphical installer for Windows, an installer for Debian 13, updates that copy the
  database first, an [encrypted backup](docs/BACKUP.md), and a panel that says how the server is and
  what to do when something is wrong.

  ![The administrator's panel: the state of the server, with everything all right, and a button that makes a copy](docs/images/panel.webp)

The media folders are only ever read. Everything the server makes itself lives in its own folder.

**What leaves your home.** Once a night, and when an administrator presses a button, the server asks
[Filmweb](https://www.filmweb.pl) for the genre, year and length of films: one title from a file name
at a time, and nothing about the people who watch. Both installers ask about it once. Switch it off
in the panel (*Indexing → Genres and years of films*) or with `[titles] enabled = false` in the
private configuration. Nothing else is sent anywhere unless you set it up: mail through your own
server, or an anti-bot provider for the sign-in page.

## Installing

Both installers check the machine, ask a few questions and list every change. Nothing changes until
you confirm. Neither touches your router or DNS: they tell you the exact values to set.

| | Windows | Debian 13 |
|---|---|---|
| Install first | [WampServer](https://www.wampserver.com/en/) 64-bit, started once: its tray icon must be green | nothing |
| Download from *Releases* | `TryHackX-Media-Server-<version>-windows.zip` | `TryHackX-Media-Server-<version>-debian.tar.gz` |
| Before unpacking | file *Properties* → tick **Unblock** | nothing |
| Start | `Install.cmd` | `sudo bash install-debian.sh` |
| Rehearsal, no changes | `Install.cmd -DryRun` | add `--dry-run` |
| Media folders | anywhere on local disks | outside `/home` and `/root`, for example `/srv/media`, readable by `www-data` |
| Full guide | [docs/INSTALL-WINDOWS.md](docs/INSTALL-WINDOWS.md) | [docs/INSTALL-DEBIAN.md](docs/INSTALL-DEBIAN.md) |

Python, FFmpeg and Debian's packages are added by the installers when they are missing. On Windows,
the account that approves the administrator prompt owns the installation.

### Four ways of access

| | Who can open it | What you need |
|---|---|---|
| **This computer only** | this computer | nothing |
| **Home network** | devices at home, over plain HTTP: passwords travel unencrypted and the app cannot be installed on a phone | nothing |
| **Own domain** | everyone, at `https://your-domain/` | a domain that points here, ports 80 and 443 |
| **Through a VPS** | everyone, at your domain; your home address stays hidden | a domain, a rented VPS with Debian or Ubuntu, port 443 forwarded on the home router |

The installer prepares the VPS too: over SSH on Debian, or with a folder of files and one script. More
in [docs/PUBLIC-EXPOSURE.md](docs/PUBLIC-EXPOSURE.md).

### From a clone

A clone has the sources without a built interface, so the installer builds it: it needs Node.js LTS,
which it offers to install, and about 2 GB of free memory. On Windows first install git
(`winget install --id Git.Git -e`), then close PowerShell and open it again.

```bash
git clone https://github.com/TryHackX/media-server.git
cd media-server
```

Then start the installer as above. Packs of your own go into `frontend/vendor/` before that.

### Afterwards

Run the installer again to change the media folders or the way of access, add an administrator,
update, repair or uninstall. On Debian add `--reconfigure`, `--uninstall` or `--status`; `--help`
lists the rest. Your films and music are never touched.

- **Update**: start the installer from a newer archive, or `git pull` and start it from the clone. It
  copies the database first. On Debian a release that does not answer is replaced by the previous one;
  on Windows an update that was interrupted is finished by starting the wizard again.
- **Forgotten password**: by mail from the sign-in page, or by a link from the panel (*Accounts*). When
  nobody can sign in: `media-server account-password --username NAME`. How to start such commands on
  each system: [docs/COMMANDS.md](docs/COMMANDS.md).
- **Backup**: [docs/BACKUP.md](docs/BACKUP.md). One command makes an encrypted copy of the
  settings, the keys and the database.

### By hand

Both guides describe the same steps as commands: *By hand*. Registration is off at first,
so after an installation by hand create the first account yourself:

| Windows, in the server's folder | Debian |
|---|---|
| `.venv\Scripts\media-server.exe account-create --username NAME --php C:\wamp64\bin\php\php8.x.y\php.exe` | `sudo media-server account-create --username NAME` |

## What the interface includes

The release carries every visualiser whose code and presets may be passed on: **Internal** (the
project's own), **MilkDrop** with butterchurn's presets, **Geiss**, **AVS (Winamp)** with the 17
presets of mscopes, **VoltViz**, **Sound Forms** and **Retro Classics** (Atari Video Music, tracker
screens, VSG+ and the project's own versions of Cthugha). Favourites gather presets from all of them.

![A MilkDrop preset fills the window above the player: glowing swirls over dark water at sunset](docs/images/visualizer-milkdrop.webp)

One search goes through every preset at once:

![The preset list searched for "crystal" finds presets in several visualisers, over a spiked sphere that moves with the music](docs/images/visualizer-list.webp)

One of the project's own:

![Northern lights over a lake that mirrors them](docs/images/visualizer-fable.webp)

Collections that may not be passed on are not here: Winamp AVS packs, further MilkDrop packs and
their textures, Shadertoy shaders, Font Awesome Pro. Put your own copies in `frontend/vendor/` before
building; [docs/VENDOR.md](docs/VENDOR.md) describes the layout. *Shaders* appears only then, and
AVS gets its preset packs. Such files must never go into a public repository.

## How it works

PHP checks who is asking and issues a short-lived signed ticket. A Python service moves the bytes, so a
long film never blocks a PHP worker. TypeScript draws the interface. Apache stands in front of all
three. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

**Requirements**: Python 3.11 to 3.14; PHP 8.1 or newer with `pdo_mysql`, `openssl`, `mbstring`,
`curl` and `xmlreader`; MySQL 8.0.19 or newer, or MariaDB 10.5.2 or newer; Apache 2.4. FFmpeg is needed
for the compatibility mode, thumbnails and subtitles. The installers check all of this.

## Documentation

| | |
|---|---|
| Installing | [Windows](docs/INSTALL-WINDOWS.md), [Debian](docs/INSTALL-DEBIAN.md), [ways of access](docs/PUBLIC-EXPOSURE.md) |
| Using and keeping it | [commands](docs/COMMANDS.md), [backup](docs/BACKUP.md), [own presets, textures and icons](docs/VENDOR.md), [changes](docs/CHANGELOG.md) |
| Developing | [start here](docs/DEVELOPMENT.md), [architecture](docs/ARCHITECTURE.md), [interface](docs/FRONTEND.md), [visualisers](docs/VISUALIZERS.md), [scanning](docs/CATALOG-WORKER.md), [subtitles](docs/SUBTITLES.md), [releasing](docs/RELEASE.md) (in the repository only) |
| Security | [what protects the server and how to report a hole](SECURITY.md) |

## Licence

MIT, see [LICENSE](LICENSE). Where the parts come from is in [NOTICE.md](NOTICE.md). Preset packs and
Font Awesome Pro that an owner adds keep their own licences and are never part of this repository.
