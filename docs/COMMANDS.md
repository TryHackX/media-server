# Server commands

**Windows**, in the server's folder:

```powershell
.venv\Scripts\media-server.exe check
```

**Debian:**

```bash
sudo media-server check
```

The table gives what follows `media-server`.

| Command | What it does |
|---|---|
| `check` | checks the settings and the folders, with `--database` the database too |
| `migrate` | creates the tables and changes them after an update. On Windows add `--as-user root`: the program's own account may not |
| `account-create --username NAME` | creates an administrator and asks for a password (12 characters or more). `--role admin` or `--role user` gives fewer rights |
| `account-password --username NAME` | sets a new password, signs the account out everywhere and voids the links mailed to it |
| `roots list` | lists the media folders and their kinds |
| `roots sync --kind music=music --kind movies=movies` | records what each folder holds (`music`, `movies` or `mixed`) without scanning it |
| `maintenance` | does the whole nightly run now; `--only metadata` does one part of it |
| `scan --root music --kind music` | shows what changed in a folder; `--apply` saves it, `--metadata` queues new files for reading |
| `metadata-worker --limit 500` | reads music tags and film details from the queue |
| `title-worker --root movies` | looks up genres and years of films on Filmweb |
| `join-moved` | lists ratings left behind under former file names; `--apply` joins them to the files |
| `clear-episode-years` | counts episodes that carry the year their series began in; `--apply` takes it off, make a copy of the database first |
| `cache-prune` | lists thumbnails, subtitles and converted music of files that are gone; `--apply` removes them |
| `serve` | runs the service in this window; normally the system does it |
| `token file music "Artist/Album/track.flac" --inline` | a ticket for one file, for finding faults |
| `token archive --item "music=Artist/Album"` | a ticket for a ZIP archive |

Every command lists its options with `--help`. They speak Polish on a Polish system and English on any other; the JSON of a report is the same on both.

- **A password** never goes on the command line: the program asks for it, and a script passes it on the first line of standard input with
  `--password-stdin`.
- **The account commands** need PHP, because it makes the hash of a password. With WampServer name it yourself:
  `--php C:\wamp64\bin\php\php8.x.y\php.exe`.
- A second scan, reading or title lookup at the same time simply refuses.
