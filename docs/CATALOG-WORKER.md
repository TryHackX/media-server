# Scanning the library

The worker is a command of its own in Python, outside HTTP, Apache and PHP. It finds what changed in the media folders and saves a ready
catalogue in the shared database. It never changes a media file, and it must never be started from PHP or inside a visitor's request.

## A scan, step by step

Usually the nightly run does it. By hand (`COMMANDS.md` says how to run commands on each system):

```text
media-server scan --root music --kind music                        what changed, saving nothing
media-server scan --root music --kind music --metadata --apply     save it, and queue files for reading
media-server metadata-worker --limit 500                           read files from the queue, music and films
```

Without `--apply` the JSON only says how many files are new, changed, unchanged, moved, missing and skipped.

## What the worker reads

| Kind | Reader | Saves |
|---|---|---|
| audio | Mutagen (tags), and `ffprobe` for what it does not know | `title`, `artist`, `album`, `duration_ms`, `audio_codec`, `release_year`, `metadata_json.audio` |
| video | `ffprobe` | `duration_ms`, `video_width`, `video_height`, `video_codec`, `audio_codec`, `frame_rate`, `is_hdr`, `metadata_json.video` |

- `ffprobe` is taken from the folder of the configured FFmpeg (`stereo.ffmpeg_path`). Without it films wait and music goes on.
- Mutagen reads in one child process, replaced after a failure and every 2000 files, and `ffprobe` is a process of its own. A damaged file
  does not stop the worker, and a time limit ends only that one job.
- A tag removed from a file leaves the library at the next reading, and the title goes back to the file's name. This concerns only values that
  came from tags before (`metadata_json.audio.tagged`); data from elsewhere, such as an old import, stays.
- HDR is recognised by the transfer curve (`smpte2084`, `arib-std-b67`); `bt2020` alone counts only with 10 or 12 bits. A cover inside a file
  is a video stream too, and is known by `disposition.attached_pic`, not by its codec, because old cameras filmed in Motion JPEG.
- A scan compares `size + mtime` and opens only files without a fingerprint of their content (`fingerprint.py`, two short reads).
- **To read everything again after a change of what is taken from a file,** raise `PROBE_SCHEMA` in `probe.py`. Both parts carry a version
  (`metadata_json.audio.schema`, `metadata_json.video.schema`), so the next scan with `--metadata` queues the files although they did not
  change.

- **New files come in by themselves** (`library_watch.py`, in the service): the system tells of every change in the folders of a source
  (`watchfiles`), and what has been left alone for three minutes is scanned, that part of the source only, and read at once. A folder waits for
  everything being copied into it, and a file for whoever writes it. A source on another computer is compared with what it held, every quarter
  of an hour; so is one the system has no room to watch (`fs.inotify.max_user_watches`). `/health/status` says which sources are listened to.
  Switching it off in the panel closes the folders within half a minute, so a USB disk can be taken out.
- **A part of a source** can be scanned by itself (`Part` in `catalog.py`): the menu of a folder on the page does it. Only that part is read, and
  only in it a file can be found missing; the rest is taken from the catalogue, so the counts of the folders above stay right. The row of such a
  scan names its folders in `catalog_scans.part`.

## What a scan never does

- It does not follow links, junctions or other reparse points inside a source.
- It sees only the configured sources; the top folder is resolved and has to exist.
- Two processes never write one source at a time: an advisory lock in the database keeps them apart.
- Rows are saved in batches, and missing files are marked only after a whole, successful scan.
- A folder that cannot be opened is skipped and named, and its files stay in the library as they were. The same goes for a folder that was
  gone for a moment. When the top folder is another one after the scan than before it (a disk was unplugged), the scan ends with an error and
  hides nothing.
- An interrupted process saves `failed` or `cancelled` and does not mark anything as missing.
- Bins, thumbnails and system folders (`#recycle`, `@eaDir`, `.Trash-1000`, `WindowsApps`…) are not part of the library.
- An empty source that was not empty before, and the loss of most of a large one, are refused. Use `--allow-mass-missing` only after checking
  that the disk is mounted and reading what the scan says without `--apply`.
- “Removed” is soft: a row gets `catalog_status = missing` and `deleted_at`. Ratings and plays are not deleted.

## A file under a new name

A scan knows a file by its path. When one known file is not in its place and one new file has the same content (the size and the first and
last 64 KiB), the old row gets the new path and keeps its number, and with it ratings, progress, playlists, corrections and covers
(`moved.py`). A folder whose files have all gone to one new folder keeps its number too, so guest links and remembered queues go on working.
When several files are the same, the scan does not guess: it names them, and the ratings stay with the old row. A file whose tags were
changed as well has other content, so it is new.

Ratings left behind by renames before this version, and by libraries added anew, are joined by a separate command. First it lists what it
would join and what it would leave alone:

```text
media-server join-moved
media-server join-moved --apply
```

Before `--apply` make a copy of the database (`scripts/secret-backup.py database`): nothing else takes the joining back.

## Kinds of sources

A `music` source takes the usual audio files, `movies` the usual films, and `mixed` both. Images (covers, posters) and harmless extra files
(subtitles, `.nfo`, `.cue`) are saved with `media_kind` `image` or `other` and counted in the report (`images`, `auxiliary`). They are not
played, but serve as pictures of folders.

Files are listed with `os.scandir` and never read whole. The database is written in batches of 500 rows, `--batch-size` from 10 to 5000.

## The state of a scan

Every run that saves has a row in `catalog_scans`: `running`; `completed`, when the whole source was read and the missing were marked in one
step; `failed`, when the scan or the database reported an error; `cancelled`, when the process was interrupted. The next scan closes a row left
by a service that was switched off.

`error_count` counts skipped files and folders, and `error_text` has a line for each thing the panel should show: a sentence and, after a tab,
what it is about.

The queue uses `background_jobs` with `queued`, `running`, `done` and `failed`. The key of a job holds the file's number, its time and the
version of the reading, so a repeated scan makes no duplicates.

An error of one file, also a value the database will not take, ends only its own job. The file goes back to the queue by itself after an hour,
6 hours, a day and 3 days, and then waits for the “Try again” button. A job on which a run broke off three times fails too. Failed jobs of files
no longer in the library go away. Only a database that does not answer ends the whole run.

The queue can be emptied with `metadata-worker` or in the panel (Indexing, “File-reading queue”), in parts or all at once. A second press while
it works gets `409`, because one worker works at a time. Reading a film takes about 0.1 s, a track a few milliseconds.

## The nightly run

One command does it all: `media-server maintenance`. It scans every configured source, reads the queue, looks up a portion of film genres,
makes the thumbnails that are missing, measures how loud tracks are and forgets old traces of sign-ins, in this order.

- Reading ends with the queue or after two hours (`--metadata-minutes`), and the rest waits for the next night; `--metadata-limit` sets a
  smaller portion.
- An error of one step does not stop the others: a failure of Filmweb must not hold up the reading of files.
- The kind of a source comes from `media_roots`, so a source nobody has scanned yet is **skipped with a reason** and not guessed from its name.
- The exit code is not zero when any step failed.

**Thumbnails** (`make_thumbnails()` in `thumbnails.py`): the newest files first, one at a time, for half an hour a night at most
(`--thumbnail-minutes`, zero switches it off), so a folder opened for the first time has its pictures. Each picture has a copy 480 pixels
wide beside it, for cards. What is made already is told from the catalogue and the folder of thumbnails, so the disks with the films rest.

**Loudness** (`loudness.py`): a track whose tags say it (ReplayGain, R128) is not opened. FFmpeg listens to the others whole, one at a time and at
low priority, beginning with the most played, for an hour a night at most (`--loudness-minutes`, zero switches it off). `media_items` keeps
`loudness_gain` (how much to add to reach the level of ReplayGain, in dB) and the version of the file it was measured on. A changed file is
measured again, and one that cannot be read is not tried twice. The player only turns down (`evenLoudness()` in `shared/player-state.ts`).

On Debian the timer `tryhackx-media-maintenance.timer` starts it (a `oneshot` service), on Windows the task “TryHackX Media Maintenance” with
`scripts\run-maintenance-windows.ps1`. Scanning, reading and titles have locks of their own in the database, so a second run only refuses.
