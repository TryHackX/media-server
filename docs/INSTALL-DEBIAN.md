# Installing on Debian 13

Python, Apache and systemd, without Docker. Every version of the program lies in a directory of its own, and the link `current` moves to the new one only
when that one answers. Usually the **installer** is enough; after it come the same steps as commands.

## With the installer

### Before you begin

1. **Debian 13** with systemd, the internet and root access (`sudo`, or `su -` where there is none). On another release the installer warns and asks whether
   to go on.
2. **The program**, one of two ways:
   - **A release package**, `TryHackX-Media-Server-<version>-debian.tar.gz`, from the *Releases* page. The page is built already.
   - **A clone from GitHub.** The installer builds the page itself, at every installation and update, and asks about Node.js from Debian's packages. It
     needs about 2 GB of free memory. Put packs of your own (presets, textures, Font Awesome Pro) into `frontend/vendor` first, as `VENDOR.md` describes.
3. **Media folders outside `/home` and `/root`**, for example in `/srv/media`, readable by the account `www-data`. The service does not see home
   directories, and a link does not help; only a mount does (`mount --bind`).
4. For **your own domain**: a DNS record that points at this server, and open ports 80 and 443. For access **through a VPS**: a domain, a rented VPS with
   Debian or Ubuntu, and port 443 redirected on the home router.

### Starting

From a package:

```bash
tar xzf TryHackX-Media-Server-X.Y.Z-debian.tar.gz
cd TryHackX-Media-Server-X.Y.Z
sudo bash install-debian.sh
```

From a clone:

```bash
sudo apt install git
git clone https://github.com/TryHackX/media-server.git
cd media-server
sudo bash install-debian.sh
```

The installer speaks Polish on a Polish system and English on any other; `--lang en` or `--lang pl` chooses. The options below follow
`sudo bash install-debian.sh`:

| Option | What it does |
|---|---|
| none | an installation with questions, and when the server is there already, a menu of changes |
| `--dry-run` | a trial: the whole way, but commands and files are only printed |
| `--reconfigure [what]` | `folders`, `access`, `admin`, `update`, `migrate` or `vps` |
| `--rotate` | a new certificate of the house without a break (access through a VPS) |
| `--uninstall` | removes what the installer created |
| `--status` | what is installed |
| `--answers file.toml` | no questions, answers from a file |

`--plain` asks in the console instead of in windows, and `--help` shows every option.

### Four ways of access

| Way | What Apache does | Firewall | Certificate |
|---|---|---|---|
| **This computer only** (C) | port 80, for itself only | no change | none |
| **Home network** (D) | port 80, private addresses | port 80 for the home network | none, so passwords go without encryption |
| **Own domain** (S) | port 443, and 80 only redirects | SSH, 80 and 443 | Let's Encrypt, a file of your own or a temporary one |
| **Through a VPS** (P) | port 443, for the VPS only | 443 only from the address of the VPS | the house's own certificate, pinned on the VPS |

`PUBLIC-EXPOSURE.md` describes what each way means for security.

### What it asks and what it changes

It asks about the way of access, the media folders, Filmweb, the administrator's account and the firewall. Before doing anything it shows the full list of
changes and waits for a “yes”. Then it:

1. installs missing packages and switches on Apache's modules. An Apache that hands PHP to PHP-FPM stays that way;
2. creates the database with two accounts: one only reads and writes data, the other (`…_ddl`) changes tables;
3. saves the private configuration in `/etc/tryhackx-media-server`;
4. builds a release in `/opt/tryhackx-media-server` and starts the service and the nightly systemd jobs;
5. makes the administrator's account, the certificate, the firewall rules and Apache's sites. When `configtest` turns them down, all files go back;
6. adds the command `sudo media-server …` and checks that the page answers.

The first indexing starts in the background; to follow it: `journalctl -u tryhackx-media-maintenance -f`.

Every system file from the installer begins with the line `# TRYHACKX-MEDIA-SERVER-MANAGED v1`. The installer does not touch a file without it, and copies of
the replaced ones lie in `/var/backups/tryhackx-media-server/`.

### The firewall

- **The installer does not rebuild a firewall that works already.** To a `ufw` that is on it only adds the server's rules. Another one (`firewalld`, nftables
  of your own) it does not touch at all, and prints the ports to open.
- **When it switches `ufw` on itself,** it leaves access to the computer: SSH on each of its ports, and at home the whole home network. It names other
  services of this computer in the plan, because they may stop being reachable; add their ports in `[firewall] extra_ports` of the answers file.
- **SSH from outside the house**, with access from the home network and through a VPS, stays open only for the address the installer was started from.
- **Docker containers** go around `ufw`; the plan warns about it.
- The server's rules carry the comment `tryhackx-media`, and the rules of access to the computer `tryhackx-media-reach`. An uninstall removes the first, and
  the second only together with the firewall.

### Access through a VPS

The installer sets up the house by itself, and for the VPS it leaves `/etc/tryhackx-media-server/vps-bundle/`: the script `vps-setup.sh`, which does
everything, a guide step by step with your real values, and the same files one by one.

The installer offers to run the script over SSH: it shows the fingerprint of the VPS's key to confirm and trusts only that key afterwards, and the `ssh`
program itself asks for the password. You can also do it yourself:

```bash
sudo scp /etc/tryhackx-media-server/vps-bundle/vps-setup.sh root@203.0.113.10:
ssh -t root@203.0.113.10 'bash vps-setup.sh --lang en'
```

The script can be run many times. When something fails, it puts the previous files back. Exit code 3 means: the VPS is ready, the house does not answer yet
(the router or the address). `--remove` takes the configuration off.

Two things are left to you: a DNS record of the domain with the address of the **VPS**, and port 443 redirected on the router to this computer. When the VPS
is set up anew, remove its old key: `sudo ssh-keygen -R <address> -f /etc/tryhackx-media-server/vps_known_hosts`.

**`--rotate`** replaces the house's certificate without a break: for a moment the VPS trusts both the old and the new one, and when the house does not answer
with the new one, the old one comes back.

### Changing settings, updating, uninstalling

- **`folders`**: add, remove, change the kind. A folder taken off the list disappears from the page, and added again it comes back with its ratings and
  history. An unplugged disk stops nothing. Folders cannot be changed from the panel in the browser, so that a stolen administrator account cannot expose the
  whole disk.
- **`access`**: the configuration, the firewall and Apache change together, and when anything refuses, all of them go back, also after a broken SSH
  connection.
- **`admin`**: another administrator. A forgotten password: `sudo media-server account-password --username NAME`.
- **`update`**: from a new package, or from a clone after `git pull`. First a copy of the database goes to `/var/backups/tryhackx-media-server/database/` (after
  a successful update the five newest stay), then the new release, which goes back to the previous one by itself when it does not answer. A file you corrected
  by hand stays, and the new version lies beside it with the ending `.new`.
- **`migrate`**: a copy of the database and only the changes of tables. **`vps`**: the bundle for the VPS anew.
- **`--uninstall`**: services, Apache's sites, firewall rules and the program. It asks separately about the cache, the configuration, copies of the database and
  the database itself, and the summary says what stays. It never removes films, music or Debian's packages.

### Without questions: an answers file

Examples are in `installer/debian/examples/`. A password is not written in the file: the administrator's comes from `admin.password_file` (a file with
`chmod 600`) or from the variable `TRYHACKX_ADMIN_PASSWORD`, passed with `sudo --preserve-env=TRYHACKX_ADMIN_PASSWORD`. An unknown key is an error, and all
errors are shown at once. For a change, the file changes only what is in it. Setting up a VPS over SSH without questions needs a key
(`vps.ssh_identity_file`) and a fingerprint (`vps.ssh_host_fingerprint`).

### When something goes wrong

- **The log** of every run: `/var/log/tryhackx-media-setup-<date>.log`, without passwords.
- **An interrupted installation:** start the installer again, and it finishes with the same folders and database.
- **The service does not answer on port 8765:** almost always a folder that `www-data` may not read. `curl http://127.0.0.1:8765/health/ready` says which.
- **Let's Encrypt refused:** DNS does not point at this server yet, or port 80 does not get through. You can accept a temporary certificate for now, and later
  use `--reconfigure access`.
- **Apache rejected the new configuration:** the files are back already; the message quotes `apache2ctl configtest`.

## By hand

The same steps as commands, for a server with a domain of its own. Other ways of access differ only in step 7 and two entries of the configuration;
`PUBLIC-EXPOSURE.md` describes them. The program may lie anywhere, below in `~/src/media-server`: the release script copies it to `/opt` itself.

### 1. Packages

```bash
sudo apt update
sudo apt install python3 python3-venv apache2 libapache2-mod-php \
    php-cli php-mysql php-mbstring php-curl php-xml \
    mariadb-server mariadb-client ffmpeg curl certbot
sudo a2enmod proxy proxy_http headers ssl deflate filter
```

Only when the page is built from a clone:

```bash
sudo apt install nodejs npm
```

Without FFmpeg the server works, but there are no thumbnails, no lengths of films, no subtitles from files and no compatibility mode.

### 2. The database and two accounts

Make up two different passwords. `sudo mariadb`, and in it:

```sql
CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'media_server'@'localhost' IDENTIFIED BY 'password-of-the-program';
CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY 'password-of-the-program';
GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
CREATE USER 'media_server_ddl'@'localhost' IDENTIFIED BY 'password-for-the-tables';
CREATE USER 'media_server_ddl'@'127.0.0.1' IDENTIFIED BY 'password-for-the-tables';
GRANT ALL PRIVILEGES ON `media\_server`.* TO 'media_server_ddl'@'localhost', 'media_server_ddl'@'127.0.0.1';
```

The backslash is needed in `GRANT` only: a bare `_` means any character there, so the account would open a database `media-server` too.

### 3. The configuration

First the program's, with a password that is not shown while you type:

```bash
cd ~/src/media-server
sudo install -d -m 0750 -o root -g www-data /etc/tryhackx-media-server
read -rs -p "The program's password for the database: " MEDIA_SERVER_DB_PASSWORD; echo; export MEDIA_SERVER_DB_PASSWORD
sudo --preserve-env=MEDIA_SERVER_DB_PASSWORD python3 scripts/install.py --config-only \
    --config /etc/tryhackx-media-server/config.local.toml \
    --music-root /srv/media/music --movies-root /srv/media/movies \
    --base-url https://your.host/
unset MEDIA_SERVER_DB_PASSWORD
```

Then a copy of it for the account that changes tables:

```bash
sudo install -m 0600 /etc/tryhackx-media-server/config.local.toml /etc/tryhackx-media-server/config.migrate.toml
sudo chown root:www-data /etc/tryhackx-media-server/config.local.toml
sudo chmod 0640 /etc/tryhackx-media-server/config.local.toml
sudo nano /etc/tryhackx-media-server/config.migrate.toml
```

In `config.migrate.toml` change two values in `[database]`: `user = "media_server_ddl"`, and `password` to the one for the tables. To keep the server from
asking Filmweb about genres of films, add `--no-title-lookup` above. Without `--base-url` the links in e-mails do not work.

### 4. The first release

```bash
cd ~/src/media-server
sudo bash scripts/release-debian.sh --migrate \
    --migrate-config /etc/tryhackx-media-server/config.migrate.toml \
    --no-service --no-health
```

From a clone add `--build-frontend`. The script copies the program, builds the Python environment from packages with checked sums, creates the tables and sets
`current`.

### 5. The service, the jobs and the command

```bash
sudo cp deploy/systemd/tryhackx-media-* /etc/systemd/system/
sudo install -m 0755 deploy/debian/media-server /usr/local/sbin/media-server
sudo systemctl daemon-reload
sudo systemctl enable --now tryhackx-media-transfer
curl --fail --silent --retry 30 --retry-connrefused --retry-delay 1 http://127.0.0.1:8765/health/ready
```

The answer `"status":"ready"` means that the service runs and sees the folders.

### 6. The folders and the first account

```bash
sudo media-server roots sync --kind music=music --kind movies=movies
sudo media-server account-create --username your-name
sudo systemctl enable --now tryhackx-media-maintenance.timer tryhackx-media-digest.timer
sudo systemctl start --no-block tryhackx-media-maintenance
```

The first command says what each folder holds (`music`, `movies` or `mixed`); without it the nightly run skips the folder. The last one starts indexing in the
background. Without an account nobody can sign in, because signing up is switched off at first.

### 7. The certificate and Apache

The certificate first, because Apache does not start when a file it names is missing:

```bash
sudo certbot certonly --webroot -w /var/www/html -d your.host --deploy-hook "systemctl reload apache2"
```

Then three files:

```bash
cd ~/src/media-server
sudo cp deploy/apache/media-next.conf.example /etc/apache2/conf-available/media-next.conf
sudo cp deploy/apache/media-transfer.conf.example /etc/apache2/conf-available/media-transfer.conf
sudo cp deploy/apache/media-vhost.conf.example /etc/apache2/sites-available/tryhackx-media.conf
sudo sed -i 's/^    Require local$/    Require all granted/' /etc/apache2/conf-available/media-transfer.conf
sudo nano /etc/apache2/sites-available/tryhackx-media.conf
```

In the host enter the name of the domain, `/opt/tryhackx-media-server/current`, `/etc/tryhackx-media-server/config.local.toml` and the paths of the
certificate. The line with `sed` opens files to visitors from the network too; a signed ticket, which the page gives to those who are signed in, protects them.
The host brings in both files from `conf-available`, so do not enable them with `a2enconf`. In the end:

```bash
sudo a2ensite tryhackx-media
sudo apache2ctl configtest && sudo systemctl reload apache2
sudo certbot renew --dry-run
```

Run the test after `a2ensite`: before it Apache does not read this file.

### 8. A check

`https://your.host/` shows the sign-in page, and the account from step 6 works. `sudo media-server check --database` checks the settings, and
`PUBLIC-EXPOSURE.md` has the whole list, “Before you call it working”.

## After the installation

### What lies where

| Path | What is there |
|---|---|
| `/opt/tryhackx-media-server/current` | the release that runs; beside it `previous` and `releases/` |
| `/etc/tryhackx-media-server/config.local.toml` | the private configuration |
| `/var/lib/tryhackx-media-server` | thumbnails, subtitles, converted music, statistics |
| `/var/log/tryhackx-media-server` | the service's log, and e-mails as long as there is no SMTP |
| `/var/cache/tryhackx-media-server` | visualizer packs for the next build; may be deleted |

Hardware encoding (`h264_nvenc`) does not work in the service, because its unit does not see devices. A cache moved elsewhere (`--thumbnail-cache`,
`--subtitle-cache`) has to be added to `ReadWritePaths=` in the unit.

### The nightly run

Every day at 4:15: it scans the folders, reads new files (two hours at most) and looks up genres of films. The summary of new things by mail has a job of its
own. Once a week the run cleans the cache of files that are gone; the first time it only counts. By hand: `sudo media-server cache-prune`, and with `--apply`
for real.

### Updating and going back without the installer

```bash
cd ~/src/media-server && git pull
sudo bash scripts/release-debian.sh --build-frontend --migrate \
    --migrate-config /etc/tryhackx-media-server/config.migrate.toml
```

The new release is made beside the one that runs. The script copies the database, changes the tables, moves `current` and waits for an answer. When there is
none, it goes back to the previous one. Three releases stay on the disk (`--keep`).

```bash
sudo bash scripts/release-debian.sh --list
sudo bash scripts/release-debian.sh --rollback
```

Going back with the program does not take changes of the database back, and usually does not have to. `BACKUP.md` says how to restore a copy of the database.

### Backup

Copies of the database made at updates lie on the same disk. `BACKUP.md` describes an encrypted copy of the settings, keys and database, which has to be moved
elsewhere.

### Accounts and keys

**Before you change `transfer_key`** in the configuration, reset two-step verification in the panel for the accounts that use it: their codes are encrypted
with the old key. When the key is new already and you cannot get in, `sudo media-server account-create` with another name makes a rescue account.

### Logs

```bash
curl --fail http://127.0.0.1:8765/health/status
sudo journalctl -u tryhackx-media-transfer --since today
sudo journalctl -u tryhackx-media-maintenance --since yesterday
sudo tail -n 50 /var/log/tryhackx-media-server/media-server.jsonl
```

### Limits we know about

- **The service and the page share the account `www-data`.** Another PHP application on the same Apache could read the configuration with the password of the
  database, so it is best to keep strangers' applications elsewhere.
- **The release script runs as root**, together with `npm ci` when building from a clone. A release package does not need it.
- **The systemd units** cut the service off from the system, but have no filter of system calls or addresses, because the service fetches descriptions from the
  network and starts FFmpeg.

## Cloudflare, fail2ban and connection limits

The server defends itself: it counts wrong sign-ins and unusual traffic, asks for a challenge and in the end blocks (the panel, “Security”). The three things
below are additions, and none of them is needed.

### Cloudflare

The terms of the free plans do not allow films and large files through the proxy, and all of them go from the same domain as the page. So the page's name should
stay **“DNS only”**. Turnstile (the challenge at sign-in) works without the proxy.

Whoever turns the proxy on anyway, for a page without films, needs the SSL mode “Full (strict)”, ports 80 and 443 for Cloudflare's addresses only, and the
module `remoteip` (`RemoteIPHeader CF-Connecting-IP`, `RemoteIPTrustedProxyList`), so that the server sees visitors' addresses.

### fail2ban

The installer offers it with a domain of your own. By hand:

```bash
sudo apt install fail2ban
sudo cp deploy/fail2ban/filter.d/tryhackx-media-auth.conf.example /etc/fail2ban/filter.d/tryhackx-media-auth.conf
sudo cp deploy/fail2ban/jail.d/tryhackx-media.conf.example /etc/fail2ban/jail.d/tryhackx-media.conf
sudo systemctl reload fail2ban
sudo fail2ban-client status tryhackx-media-auth
```

The page writes one line for each refused sign-in and Apache adds the address, so leave `error_log` in Apache's `php.ini` unset. To lift a ban:
`sudo fail2ban-client set tryhackx-media-auth unbanip <address>`. Behind a VPS, fail2ban at home makes no sense: everybody comes from one address, so its place
is on the VPS.

### Limits in Apache

- `deploy/apache/media-hardening-vhost.conf.example`: for the server's host. It cuts slow requests off, but not long films.
- `deploy/apache/media-hardening.conf.example`: for the whole Apache, with `a2enconf`. On a server with other sites look through the numbers first. It also
  hides Apache's version; `expose_php = Off` hides PHP's.

Apache has no limit of connections per address. A server exposed directly can have one in nftables:

```
table inet tryhackx_media_limit {
    set web4 { type ipv4_addr; flags dynamic; size 65535; }
    set web6 { type ipv6_addr; flags dynamic; size 65535; }
    chain input {
        type filter hook input priority filter; policy accept;
        tcp dport { 80, 443 } ct state new add @web4 { ip saddr ct count over 60 } reject with tcp reset
        tcp dport { 80, 443 } ct state new add @web6 { ip6 saddr ct count over 60 } reject with tcp reset
    }
}
```

Behind a VPS all connections have its address, so such a limit would block everybody at once.
