# Backup and restoring

You can download the program again, and the server scans the library anew. What was made at your place does not come back:

| What | How to copy it |
|---|---|
| the server's settings and keys, and the database: accounts, ratings, playlists, places in films | one encrypted file, described below |
| your own packs of presets, textures and icons | copy the folder `frontend/vendor` |
| films and music | a copy of the disks, your own way |

**When:** after every change of settings (folders, access, mail, certificate), and regularly for the database, for example once a week. After a failure
you lose as many days of ratings and accounts as your last copy is old.

**Where:** on another disk or computer. A copy on the same disk is lost together with it. Two are enough: the newest and the one before.

**The password of the copy** belongs in a password manager and in one place away from the computer, never beside the file. Without it nobody can open
the copy, and neither can you.

## Make a copy

Windows, PowerShell run as administrator, in the server's folder:

```powershell
.venv\Scripts\python.exe scripts\secret-backup.py encrypt
```

Debian:

```bash
sudo /opt/tryhackx-media-server/current/.venv/bin/python \
    /opt/tryhackx-media-server/current/scripts/secret-backup.py encrypt
```

The script asks twice for a password (12 characters or more), says what it took and names the file, `secrets-<date>.thxbak`. On Windows the file goes to
the folder `backups`, on Debian to `/var/backups/tryhackx-media-server/`. **Move it from there to another disk or computer.**

Useful additions:

- `--include PATH` adds a file or a folder, for example a certificate that lies elsewhere. In the copy it stands in `external/<folder>/`, and
  `external/list.txt` says where it came from.
- `--no-database` copies only the settings and the keys.
- `--config FILE` names settings that are not in the usual place.
- `--mysqldump FILE` names the program that copies the database. Usually not needed: the script finds out by itself whether it is MySQL or MariaDB.
- `database` instead of `encrypt` saves the database alone, not encrypted, as `.sql.gz`, and keeps the five newest.

## From the panel

“Make a copy now”, in the panel under “State of the server”, makes the same encrypted copy. Where it goes and what locks it is written in the
settings file and not in the panel, so whoever took over an administrator's account cannot write over the disk of the server:

```toml
[backup]
folder = "D:/Backups"                              # best on another disk
passphrase_file = "C:/Keys/media-server-backup.txt" # its first line is the password, 12 characters or more
```

Restart the service afterwards. The new copy (`panel-<date>.thxbak`) takes the place of the one before, but only after it was opened with the
password and found to hold the database; copies made by hand are left alone. Nothing is copied by itself. **Keep the password somewhere else as
well:** it lies on the same computer as the copy, so the copy helps when a disk dies, and without the password nobody opens it.

On Debian the service may write only where its unit lets it. Give it the folder with `sudo systemctl edit tryhackx-media-transfer`:

```ini
[Service]
ReadWritePaths=/srv/backups
```

## Check the copy

```powershell
.venv\Scripts\python.exe scripts\secret-backup.py list D:\copies\secrets-20261226-200000.thxbak
```

The list must have `config/config.local.toml` and `database/dump.sql`, both larger than zero. Do this after the first copy and now and then later. A copy
nobody has opened is only a hope.

## Restore a copy of the database

Needed after an update that failed. Both installers copy the database before they change it:

- Windows: `backups\database\<database>-<date>-before-<version>.sql` in the server's folder,
- Debian: `/var/backups/tryhackx-media-server/database/<database>-<date>.sql.gz`.

`database/dump.sql` from an encrypted copy will do too. Restoring **deletes the present database**, so everything added after the copy is lost. Check the
file first.

### Windows

PowerShell, in the server's folder. Begin with four values. The name of the database and the port are in `config\config.local.toml`, in the
`[database]` section:

```powershell
$copy     = "C:\TryHackX\MediaServer\backups\database\media_server-20261226-200000-before-1.0.2.sql"
$client   = "C:\wamp64\bin\mysql\mysql8.4.7\bin\mysql.exe"
$port     = 3306
$database = "media_server"
```

When the server uses MariaDB, `$client` is MariaDB's own program, for example `C:\wamp64\bin\mariadb\mariadb11.4.9\bin\mysql.exe`, and the port is
usually 3307.

1. Check the copy. The size has to be larger than zero, and the last line should begin with `-- Dump completed`:

   ```powershell
   Get-Item $copy | Select-Object Length, LastWriteTime
   Get-Content $copy -Tail 1
   ```

2. Stop the service:

   ```powershell
   scripts\stop-stage-windows.bat
   ```

3. Load the copy. Each command asks for the password of the `root` account. In a fresh WampServer it is empty, so press Enter:

   ```powershell
   & $client --host=127.0.0.1 --port=$port --user=root --password --execute="DROP DATABASE $database; CREATE DATABASE $database CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   cmd /c "`"$client`" --host=127.0.0.1 --port=$port --user=root --password --default-character-set=utf8mb4 $database < `"$copy`""
   ```

4. The database is now as it was before the update. Run the update again, or put the previous version of the program back and start the service with
   `scripts\start-stage-windows.bat`.

### Debian

```bash
copy=/var/backups/tryhackx-media-server/database/media_server-20261226-200000.sql.gz
database=media_server
sudo gzip -t "$copy" && sudo zcat "$copy" | tail -n 1     # should begin with: -- Dump completed
```

Only when that line is right:

```bash
sudo systemctl stop tryhackx-media-transfer
sudo mariadb -e "DROP DATABASE $database; CREATE DATABASE $database CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
sudo zcat "$copy" | sudo mariadb "$database"
```

Then go back to the previous version of the program (this starts the service too):

```bash
sudo bash /opt/tryhackx-media-server/current/scripts/release-debian.sh --rollback
```

or finish the update: `sudo bash install-debian.sh --reconfigure migrate`, and after it `sudo systemctl start tryhackx-media-transfer`.

## Restore the whole server

A new computer or a new disk. You need the `.thxbak` file, its password, and the package of the program in the same version or a newer one.

Always restore the settings together with the database. The codes from phones are encrypted with a key from the settings, so a database with a new key
lets in nobody who uses them.

### Windows

1. Install WampServer, Python and FFmpeg, as for a first installation (`INSTALL-WINDOWS.md`).
2. Unpack the package of the program into its final folder, for example `C:\TryHackX\MediaServer`. Do not start the wizard yet. If you use packs of your
   own from `frontend\vendor`, clone the repository instead of taking the package, put them in and build the page: `npm --prefix frontend ci`, then
   `npm --prefix frontend run build`.
3. Prepare Python in that folder:

   ```powershell
   cd C:\TryHackX\MediaServer
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install --disable-pip-version-check --require-hashes -r requirements.lock
   .venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
   ```

4. Open the copy in a folder closed to other accounts, because it will hold passwords and keys (PowerShell as administrator):

   ```powershell
   New-Item -ItemType Directory C:\restored | Out-Null
   icacls C:\restored /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
   .venv\Scripts\python.exe scripts\secret-backup.py decrypt D:\copies\secrets-20261226-200000.thxbak --output-dir C:\restored
   Copy-Item C:\restored\config\* config\ -Recurse
   ```

   `integrations\php\stage\config.local.php` and the files from `external\` go back to their places, if they were in the copy (`external\list.txt` gives
   their old paths). The house's own certificate has to come back, because the VPS trusts only that one.

5. Create the database and its account. Take the name, the account and the password from the `[database]` section of `config\config.local.toml`. In the
   database client, as `root`:

   ```sql
   CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'media_server'@'localhost' IDENTIFIED BY '<password from config.local.toml>';
   CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY '<the same password>';
   GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
   ```

   Load `C:\restored\database\dump.sql` into it with the second command of step 3 in “Restore a copy of the database”, and then bring it up to the
   version of the program:

   ```powershell
   .venv\Scripts\python.exe -m media_server --config config\config.local.toml migrate --as-user root
   ```

6. Start `Install.cmd` from this folder and choose **Repair**. The wizard restores the permissions of files, the Apache file, the firewall rules and both
   tasks, and then starts the service. When the copy had no `installer.local.json`, “Access mode” restores the Apache file.
7. If films and music lie elsewhere now, choose “Media folders” and “Change path…”. Ratings and playlists stay with the files.
8. Delete `C:\restored`.

### Debian

1. Install the server anew with the same package or a newer one (`INSTALL-DEBIAN.md`), with the same names of the database and the account as before.
2. Open the copy:

   ```bash
   sudo /opt/tryhackx-media-server/current/.venv/bin/python \
       /opt/tryhackx-media-server/current/scripts/secret-backup.py decrypt ~/secrets-20261226-200000.thxbak \
       --output-dir /root/restored
   ```

3. Stop the service and bring back the old settings and keys:

   ```bash
   sudo systemctl stop tryhackx-media-transfer
   sudo install -m 0640 -o root -g www-data /root/restored/config/config.local.toml /etc/tryhackx-media-server/config.local.toml
   sudo sh -c 'test ! -d /root/restored/config/origin || cp /root/restored/config/origin/* /etc/tryhackx-media-server/origin/'
   ```

   Do not copy `config.migrate.toml`: the new installation has its own, with its own password.

4. The database account needs the password from the restored file (the `[database]` section):

   ```bash
   sudo mariadb -e "ALTER USER 'media_server'@'localhost' IDENTIFIED BY '<password>'; ALTER USER 'media_server'@'127.0.0.1' IDENTIFIED BY '<password>';"
   ```

5. Load the database:

   ```bash
   sudo mariadb -e "DROP DATABASE media_server; CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   sudo sh -c 'mariadb media_server < /root/restored/database/dump.sql'
   sudo bash install-debian.sh --reconfigure migrate
   sudo systemctl start tryhackx-media-transfer
   ```

6. If the folders or the address changed: `sudo bash install-debian.sh --reconfigure folders` and `--reconfigure access`.
7. Delete the opened copy: `sudo rm -r /root/restored`.

## What is in the file

The first line describes the encryption (scrypt and AES-256-GCM), and after it comes a packed set of files. Without the password not even their names can
be seen, and a changed file does not open. The database goes straight into the encryption and does not lie on the disk on its way. The password of the
database never appears on the command line.
