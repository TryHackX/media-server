# Installing on Windows

The server runs in WampServer: Apache shows the page and hands over files, and a service of its own works beside it. Usually the **wizard** is enough. At
the end are the same steps as commands, for somebody who would rather do it by hand.

## With the wizard

### Before you begin

1. **WampServer 64-bit** (Apache 2.4, PHP 8.1 or newer, MySQL 8.0.19 or MariaDB 10.5.2 or newer) with the Visual C++ packages it asks for. Start it once:
   the icon should be green.
2. **Python 3.11 to 3.14** and **FFmpeg** can wait: when they are missing, the wizard shows an “Install (winget)” button, a link to the page, or lets you
   point at `ffmpeg.exe`.
3. **The program**, one of two ways:
   - **A release package**, `TryHackX-Media-Server-<version>-windows.zip`, from the *Releases* page. Before unpacking open the properties of the file and
     tick “Unblock”. The page is built already.
   - **A clone from GitHub.** The wizard builds the page itself, at every installation and update. It needs Node.js (20.19, or 22.12 and newer), which the
     wizard offers too. Put packs of your own (presets, textures, Font Awesome Pro) into `frontend\vendor` first, as `VENDOR.md` describes.

Without git install it first, and then **open a new PowerShell window**, because the old one does not see it:

```powershell
winget install --id Git.Git -e
```

In the folder where the clone should lie:

```powershell
git clone https://github.com/TryHackX/media-server.git
.\media-server\Install.cmd
```

### Starting

Double-click **`Install.cmd`** and agree to the question about administrator rights. **The account that agrees becomes the owner of the installation:** the
tasks in the Task Scheduler run on it, and only it, SYSTEM and administrators read the private configuration. It has to see the media folders too.

| Command | What it does |
|---|---|
| `Install.cmd` | installs, and when the server is there already, changes its settings |
| `Install.cmd -Language pl` | the same in Polish, `en` in English; without it the wizard speaks the language of Windows |
| `Install.cmd -DryRun` | a trial: the whole way, but every change is only described |
| `Install.cmd -DryRun -AnswerFile installer\examples\answers-vps.json` | a trial without a window, with answers from a file |

### The wizard's pages

| Page | What it asks |
|---|---|
| Welcome | the language |
| Requirements | nothing: it shows what is missing and offers to put it right |
| Location | a new folder (`C:\TryHackX\MediaServer` unless you change it), or work from this one |
| Database | the server from WampServer, its administrator, the names of the database and of the program's account |
| Media folders | at least one: music, films or mixed |
| Access | one of four ways, below |
| Administrator | a name, an e-mail (not required), a password (12 characters or more) |
| Summary | **every change** before it happens, and options to untick |
| Working | the steps and a live log; after an error “Try again” |
| Done | the server's addresses |

### Four ways of access

| Way | Who gets in | What the wizard sets |
|---|---|---|
| **This computer only** | this machine, `http://localhost/` | Apache answers only itself |
| **Home network** | devices at home, `http://192.168.x.x/` | port 80 for the local network; passwords go without encryption |
| **Own domain** | the internet, directly | ports 80 and 443, your certificate (a temporary one will do at first) |
| **Through a VPS** | the internet, and the home address stays hidden | port 443 for the VPS only, the house's own certificate, and the folder `runtime\vps-bundle` with files and instructions for the VPS |

From now on this server is at `http://localhost/`, so WampServer's start page and projects from `www` do not open there until you uninstall it. The wizard
does not set up a router, DNS or a VPS, but says what to enter. `PUBLIC-EXPOSURE.md` describes what each way means for security.

### What the wizard changes

- **The folder of the installation**: a copy of the program, open only to administrators, SYSTEM and your account, because it holds code that Apache runs
  with the rights of the system.
- **`config\config.local.toml`**: the private configuration with a random key and the password of the database.
- **The database**: a new one, and an account that can only read and write in it. The database's administrator creates the tables; that password is not
  saved anywhere.
- **WampServer**: a file of its own in `alias\`, the `DocumentRoot` of the host `localhost` in `httpd-vhosts.conf`, missing modules in `httpd.conf`, and with
  access from the internet the versions of Apache and PHP are hidden. Every file has a copy in `backups\installer\`, and when `httpd -t` turns them down,
  all of them go back.
- **The firewall**: rules in the group “TryHackX Media Server”. The general “Apache HTTP Server” rules, which let everybody in, are switched off if you
  agree, and come back when you uninstall.
- **The Task Scheduler**: `TryHackX Media Transfer Stage` keeps the service running, and `TryHackX Media Maintenance` looks for new files every night at
  4:15.
- **WampServer's services** (an option): they start with Windows. Otherwise the server is silent after a restart until somebody starts WampServer.

The first indexing starts in the background right after the installation. A large library can take hours; `logs\maintenance.log` and the panel, under
“Indexing”, show the progress.

### Changing settings, updating, uninstalling

Start `Install.cmd` again. The wizard shows the state of the server and what can be done:

- **Media folders.** “Change path…” is the same library in a new place, with its ratings and history. A folder taken off the list disappears from the page,
  and added again it comes back with everything. Folders cannot be changed from the panel in the browser, so that a stolen administrator account cannot
  expose the whole disk.
- **Access mode**, also to replace the house's certificate.
- **Add an administrator**: also the way out when somebody forgets a password.
- **Update**: from a new package, or from a clone after `git pull`. The new version reads the present settings first; when it does not accept them, the
  wizard says what to correct, and the server goes on. Before the database is changed, a copy of it is made in `backups\database` (the three newest stay).
  Until the update ends, the page says that the server is being updated.
- **Repair**: the environment, tasks, permissions, the Apache file and the firewall anew.
- **Go back to version …**: the button appears after an update from a new package. It brings back the previous files of the program, the page and Python. The
  database and the settings stay as they are, and the older version works with them. The wizard keeps one previous version, in `backups\previous`.
- **Uninstall**: takes the wizard's changes back. It asks separately about the cache, the configuration, copies of the database and the database itself, and
  the summary says what stays. It never touches films and music.

The wizard recognises an installation made with commands too, and changes nothing in it until you choose something.

### When something goes wrong

- **The log** of every run: `%TEMP%\tryhackx-media-setup-<date>.log`, without passwords.
- **The installation stopped half way:** start `Install.cmd` again from the same package, and the wizard offers to finish it in the same folder.
- **An update stopped half way:** “Try again”, or the wizard once more from the folder of the new version. “Repair” does not finish it, because it does not
  change the database. `BACKUP.md` says how to restore a copy of the database.
- **“Apache rejected the new configuration”:** WampServer's files are back already. The message quotes `httpd -t`; usually it is an error that was in
  `httpd.conf` before.
- **Port 80 is taken:** the wizard says by which program. A taken port 443 matters only with your own domain and a VPS.
- **Other devices do not connect:** “Cancel” in an old question of Windows about Apache made rules that block it. The wizard shows them on the summary and
  switches them off if you agree.
- **The home network does not work on a laptop:** the rule is for private networks. When Windows takes the home network for a public one, change its profile in
  Settings.
- **A network drive:** a service in the background does not see a letter such as `Z:\`. A folder `\\server\share` works only when it opens without signing
  in; the wizard checks that.
- **The service does not start:** the reason is in `logs\supervisor.log`.
- **The server's folder was deleted by hand:** Apache may not start. Start the wizard from any package, and it offers to clean up.

## By hand

The same steps as commands. Paste them into **PowerShell run as administrator**, in the folder of the program, for example `C:\TryHackX\MediaServer` (not
in `C:\wamp64\www`). In place of `apache2.4.x`, `php8.x.y` and `mysql8.x.y` write the versions you have in `C:\wamp64\bin`.

### 1. Requirements

WampServer, Python and FFmpeg as above, and with a clone Node.js too. In WampServer's menu, among Apache's modules, switch on `proxy_module`,
`proxy_http_module` and `headers_module`, and `deflate_module` and `filter_module` so that the page is sent compressed.

Without FFmpeg the server works, but there are no thumbnails, no lengths of films, no subtitles from files and no compatibility mode. When it is not in
`PATH`, add `--ffmpeg-path C:\...\ffmpeg.exe` in step 3.

### 2. The database and its account

In phpMyAdmin (`http://localhost/phpmyadmin`), on the SQL tab, with a password of your own in both lines:

```sql
CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'media_server'@'localhost' IDENTIFIED BY 'a-strong-separate-password';
CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY 'a-strong-separate-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
```

The backslash is needed in `GRANT` only: a bare `_` means any character there, so the account would open a database `media-server` too.

### 3. The environment and the configuration

```powershell
python scripts\install.py --music-root D:\Music --movies-root D:\Films
```

The script asks for the password from step 2 and makes `.venv` and the private `config\config.local.toml`. With a clone add `--build-frontend`. To keep
the server from asking Filmweb about genres of films, add `--no-title-lookup`. A configuration that is there already is not overwritten.

### 4. The tables

```powershell
.venv\Scripts\media-server.exe migrate --as-user root
```

The database's administrator creates them, because the program's own account may not change tables. In a fresh WampServer `root` has no password: press
Enter.

### 5. The first account

```powershell
.venv\Scripts\media-server.exe account-create --username your-name --php C:\wamp64\bin\php\php8.x.y\php.exe
```

Without it nobody can sign in, because signing up is switched off at first.

### 6. The file for Apache

```powershell
$text = [IO.File]::ReadAllText("$PWD\deploy\apache\media-next-stage-wamp.conf.example")
$text = $text -replace '(?m)^Define TRYHACKX_MEDIA_ROOT .*$', "Define TRYHACKX_MEDIA_ROOT `"$("$PWD".Replace('\', '/'))`""
$text = $text -replace 'Require all granted', 'Require local'
[IO.File]::WriteAllText('C:\wamp64\alias\media-server.conf', $text)
```

The third line keeps the server for this computer only. For other ways of access see `PUBLIC-EXPOSURE.md`.

### 7. The page at the root

In `C:\wamp64\bin\apache\apache2.4.x\conf\extra\httpd-vhosts.conf`, in the host with `ServerName localhost`, change one line, with forward slashes:

```apache
DocumentRoot "C:/TryHackX/MediaServer/public/assets/build"
```

Then check Apache and restart it:

```powershell
C:\wamp64\bin\apache\apache2.4.x\bin\httpd.exe -t
Restart-Service wampapache64
```

### 8. The service and the tasks

```powershell
.venv\Scripts\media-server.exe roots sync --kind music=music --kind movies=movies
powershell -ExecutionPolicy Bypass -File scripts\register-stage-task-windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\register-maintenance-task-windows.ps1 -PhpPath C:\wamp64\bin\php\php8.x.y\php.exe
powershell -ExecutionPolicy Bypass -File scripts\start-stage-windows.ps1
Start-ScheduledTask -TaskName 'TryHackX Media Maintenance'
```

The first command says what each folder holds (`music`, `movies` or `mixed`); without it the nightly task skips the folder. The last one starts indexing
right away.

### 9. A check

`http://localhost/` shows the sign-in page, and the account from step 5 works. To check the service:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/health/ready
.venv\Scripts\media-server.exe check --database
```

## After the installation

Run `media-server …` commands in the folder of the program: `.venv\Scripts\media-server.exe …`.

### The service

```powershell
scripts\start-stage-windows.bat
scripts\stop-stage-windows.bat
```

The task starts the service with Windows, or when somebody signs in and it is not running. The scripts know the service by its folder, so they do not stop
another program or a second installation. The supervisor in the Task Scheduler starts the service again within seconds of a failure. After five quick
failures it stops trying and leaves the reason in `logs\supervisor.log`. The service's own log is `logs\media-server.jsonl`.

`scripts\unregister-stage-task-windows.ps1` and `scripts\unregister-maintenance-task-windows.ps1` remove the tasks.

### The nightly run

Every day at 4:15, or right after the start when the computer was off: it scans the folders, reads new files (two hours at most), looks up genres of films
and once a week mails the summary of new things. The result is in `logs\maintenance.log`. Scanning, reading and genres have locks of their own in the
database, so a second run at the same time only refuses. To run it at once:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-maintenance-windows.ps1
```

Once a week the run also cleans the cache of files that are gone. The first time it only counts. By hand: `media-server cache-prune` shows what is not
needed, and `cache-prune --apply` deletes it.

### Access from the internet

The wizard is the easiest way to change the access mode. `PUBLIC-EXPOSURE.md` has everything for somebody who does it by hand. On Windows there are four
more things:

- **the firewall** lets in only the private network by default, so it needs rules for ports 80 and 443;
- **the router** has to redirect them to this computer, and a line whose address changes needs dynamic DNS;
- **the certificate**: `win-acme` is the simplest. Choose “PEM files” in it, give `public\assets\build` as the folder of the page, and
  `Restart-Service wampapache64` as the script after renewal, because Apache reads the certificate only when it starts. Port 80 has to be open too, or
  renewal does not get through;
- **versions**: `ServerTokens Prod` and `ServerSignature Off` in `httpd.conf`, and `expose_php = Off` in Apache's `php.ini`.

Protection against bots works as on Debian (`INSTALL-DEBIAN.md`), except for `fail2ban`, which Windows does not have: the server's own blocks remain, with a
list in the panel. Limits for slow requests are in `deploy/apache/media-hardening-vhost.conf.example` (it needs `reqtimeout_module`).

### Long file names

Windows by default does not open paths longer than 260 characters, so parts of albums are not seen or do not play. The wizard offers to change that on its
summary, and `media-server check` gives a ready command. Restart the server afterwards.

### Accounts and keys

A forgotten password is set with `account-password` instead of `account-create` in step 5. The account is then signed out everywhere, and the links mailed to
it stop working.

**Before you change `transfer_key`** in the configuration, reset two-step verification in the panel for the accounts that use it: their codes are encrypted
with the old key. When the key is new already and you cannot get in, `account-create` with another name makes a rescue account.

### Updating without the wizard

Copy the database (`BACKUP.md`), stop the service, replace the files of the program, then repeat steps 3, 4 and 6 and start the service. Run an interrupted
migration again: it goes on from where it stopped.

### Moving to another folder

1. Copy the folder and the database.
2. Stop the service, and as administrator run `scripts\unregister-stage-task-windows.ps1`.
3. Move everything except the Python environment: `robocopy OLD NEW /E /MOVE /XD OLD\.venv OLD\frontend\node_modules`.
4. In the new folder start `Install.cmd` and choose “Repair”.
5. In an installation made with commands also correct the folder in the file in `alias\` and in `httpd-vhosts.conf`.

### Backup

`BACKUP.md` describes what to save and how to bring it back.
