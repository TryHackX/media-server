# Changes

A dozen lines or so for each release: what a user will notice, and what has to be done when updating.

## Unreleased

## 1.9.2 (28.12.2026)

**Titles of films and series**
- Setting the genre of a whole folder no longer gives the films and series in it a title nobody chose. The program used to keep the guess that waited for review, however bad, and the start page showed it as the title. The update removes the titles that came this way; genres and years stay, and so does every title somebody confirmed.
- A folder named with both titles, such as "Polish title - Original title (2004)", is now recognised by itself: the program asks Filmweb about each of the two and takes the film or series that has both. Until now it waited for review or was not found; the works left like that are asked about again.

## 1.9.1 (27.12.2026)

**Films**
- A film whose connection dies without a word, as when a phone loses its signal for a while, goes on by itself from the same second: played as it is, in compatibility mode and on the page of a shared link. Until now it stood still until somebody jumped or opened it again.
- Compatibility mode keeps asking a server that does not answer, and says so, instead of giving up after 20 seconds.
- The speed you chose stays after a break in the network and after a long pause.
- A cursor that rests over a film for three seconds goes away, in full screen and in the window. It comes back when you move it, and a key does not bring it back.

**Under the hood**
- The newest libraries: FastAPI, python-dotenv, three.js and eel-wasm. With the last one a MilkDrop preset that takes the remainder of a very large number no longer stops with an error.
- Tested with FFmpeg 9.1 and Node 26 too.

## 1.9.0 (27.12.2026)

**Music on a phone**
- A long mix no longer eats up a data plan. The player loads a few minutes ahead of what you hear and no more: 3 unless you choose 1, 10 or no limit (*My account → Settings → Music loaded ahead*), and never more than 50 MB. On a mobile network, or with data saving on, it is one minute, if the browser can tell. Before, some browsers took a whole mix of three hours at once, over 400 MB, and in the others dragging the position bar through it took 150 MB.
- The beginning of the next track is loaded before the current one ends, so the music goes on when the network goes away between two tracks.
- After a jump the music loads by itself from the new place. A jump made without a network is remembered: when the network is back, the music goes on from there.
- A connection that dies without a word, as when a phone loses its signal for a while, is noticed: the player takes a new one and goes on from the same second. Some browsers report nothing then, and the music stood still until somebody pressed play.
- The address of a long recording lasts as long as the recording, so a jump after a quarter of an hour is as quick as one at the beginning.

## 1.8.0 (26.12.2026)

- The commands `media-server …`, the scripts for copies and for installing by hand, and the release script on Debian speak Polish on a Polish system and English on any other, as the installers do; reports in JSON stay as they were. When a copy asked for in the panel fails, the panel says why in the language of the account.

## 1.7.0 (26.12.2026)

**Guests and accounts**
- A link for a guest can open one film or one track, shows a code to scan with a phone, and can ask for a password. The administrator sees every link in the panel, under Activity, and can withdraw one.
- Somebody new can be invited with a link and sets their own password there. “I forgot my password” on the sign-in page sends a link by mail; a server without mail points to the administrator, who makes one in the panel.
- With mail set up, the owner of an account gets a letter when its password, address, two-step verification or administrator's rights change, at the old address too when it is the address. There is no link in it. The switch is in the panel, under Security.

**Films and music**
- A film played as it is shows the subtitles from a file beside it: they are in the menu of the player, and the computer need not convert the film for them.
- Subtitles made for another release of a film can be moved: “−” and “+” beside their list, half a second at a press. The film remembers it for your account.
- “Correct the descriptions” in the menu of a folder with music sets the artist, album, year and genre of all its tracks at once, shows beforehand what will change, and can be undone.
- Pictures of films and covers are made at night, so a folder opened for the first time is full at once. Cards use smaller copies and the browser keeps them for a day.

**The panel and the library**
- The panel begins with the state of the server: the media service, the disks, the run at night, mail, the certificate, and what to do when something is wrong. With mail set up, administrators get one letter when something has not worked for a day, and one when it works again.
- The panel can make an encrypted copy of the database and the keys at a press, once the settings file says where to (`docs/BACKUP.md`). The new copy takes the place of the one before after it has been checked.
- New films and tracks show in the library a few minutes after they were copied, with their descriptions, and not after the night (the switch is in the panel, under Indexing). An administrator can also have a folder checked at once, from its menu.
- Downloads from outside the house can be given a speed limit, for the evenings when a film stutters because somebody else is downloading (the panel, under Security). It is off until you set it.
- The panel, under Indexing, lists the films and tracks that lie on the disk twice, and how much room that takes. It deletes nothing.

**Installers**
- Each has one name, in English: `Install.cmd` on Windows, `install-debian.sh` on Debian. They speak Polish on a Polish system and English on any other, and an update takes the files with Polish names away.
- One spelling of every option in the guides, such as `--reconfigure access`; the Polish ones from older notes still work. The example answers and the lists inside a ZIP or a backup have English names too.

**Windows**
- When Task Scheduler takes the order to start the service and does nothing (Windows can do that for a few minutes after a task is registered), the service starts without it, with ordinary rights and without a window, and the installation or update goes on. Before, it was taken back.
- The service also starts when somebody signs in, if it is not running yet.
- The last page of the wizard says that the library is being indexed only when the indexing has really begun.

## 1.6.0 (26.12.2026)

**Before updating**
- Accounts that nobody confirmed for 14 days now go away at night, and their address can be used again. Look through them in the panel before updating; the number of days is there too, under Security.

**The page**
- A cover is saved the way you see it, for a film too, and the card shows it at once. A field you clear stays empty, and “Go back to the file's tags” undoes your corrections.
- Signing up says who opens the account. Letters come once and in the account's language, and when one cannot be sent the panel says why.
- A service that watches the site from outside has an address to ask: `docs/PUBLIC-EXPOSURE.md`, at the end.
- “Next episodes” says nothing of a series while one of its episodes is left part-way. It used to offer the one after it.

## 1.5.0 (26.12.2026)

**Before updating**
- Packs of your own (presets, textures, ports) go only to somebody signed in. With an Apache file of your own, copy the `TRYHACKX_PACKS_KEY` block from the example in `deploy/apache` and restart Apache.

**Visualizers**
- 24 new AVS presets made for this project come with every installation, as the pack “Starter”.
- Auto passes over presets too heavy for the device, such as a television or an older phone; you can still choose them. The panel has a quality button: adapting, saving or full.

**The page**
- The queue closes when you press anywhere beside it, the player included.
- The lists on “My account” can be searched and filtered and are read a page at a time. The browser remembers how long a page you like.
- The administrator's panel fills a wide window, and what is on or off is a switch.

## 1.4.0 (26.12.2026)

**Before updating**
- For the first nights the server measures how loud tracks are, for an hour a night at most.
- Episodes no longer get the year their series began in. `media-server clear-episode-years --apply` takes old entries off; make a copy of the database first.

**Films and music**
- A series remembers subtitles and sound: you choose once, and the next episodes begin the same way on every device. After three episodes without a press the film asks whether you are still watching.
- Tracks play at a similar loudness (the switch is in the account's settings), and the moon in the player stops the music at a chosen time.
- Series: every one you began stays in “Next episodes”, the parts of a film do not start by themselves one after another, and “odc01” and numbers above 999 are recognised.
- Genres and years of films: titles such as “T-34” and “Ocean's 11”, and films from discs, are no longer mixed up. The panel shows every uncertain match and says who settled it. Some questions about films from discs open again after the update.
- “From the beginning” pressed by mistake does not lose the place in a film.

**Playlists, ratings and links**
- The menu of a playlist has “Remove from the playlist” with “Undo”, the library also shows the playlists of others in the house, and an import asks when it is not sure and can be come back to.
- Ticked tracks and films have a bar: play, add to a playlist, love, genre and download, with “Undo”. A whole folder can be added to a playlist from its menu.
- The rules of a smart list can be changed, and the page says at once how many items fit.
- Every guest link that works can be withdrawn from the account, and guests no longer take places from the house.
- Ratings in CSV open in a Polish Excel and come back from it.

**The page**
- On a television you walk the page with the arrows of the remote, a film takes the whole screen, and you can sign in with a phone and a code from the screen. It needs a browser from Chromium 107 on, usually a television from 2024 or later.
- Plays, ratings and loves from moments without a network are saved by themselves when the connection is back.
- Downloads: a refusal is a short message and the music plays on. The browser can finish a broken download for another 12 hours, and a ZIP opens also when one file disappeared meanwhile.

**Visualizers**
- Visualizers are lighter: they run smoothly on a 4K screen and on a weaker computer, changing them does not stop the page, also in Firefox, and memory does not grow during a night in Auto.
- Presets with vulgar names are not shown to guests. For yourself you can hide them in the account's settings. MilkDrop textures download many times faster on a phone.

**Installers**
- When updating, the Windows wizard keeps the version it replaces, and its status page has a “Go back to version …” button. It also says when the scheduled task with this server's name runs somebody else's script.
- New versions of the Python libraries, with the security fixes of PyMySQL and Starlette. The installer downloads them when updating.
- All guides are in English.

## 1.3.0 (26.12.2026)

**Before updating**
- Make a copy of the database, and update the page, PHP and the service together (the installer does this by itself). After the update everybody signs in once more, also on a television.
- Apache's logs no longer get the keys of guest links. With an Apache file of your own, copy the three lines before `CustomLog` from `deploy/apache/media-vhost.conf.example` and delete the old logs.
- After the first scan the program reads the descriptions of the whole library anew, once, at night, for two hours a night at most. The command `join-moved` shows ratings lost through old renames.

**The library**
- Renaming or moving a file or a folder no longer cuts it off from its ratings, playlists, progress and guest links. A folder taken off the list and added again comes back with everything it had.
- Search, filters and the queue from the top of the library cover all disks, and “zolw” finds “Żółw”.
- One odd file, a folder without permissions or an unplugged disk does not stop a scan or the reading of descriptions. The panel says what was skipped and why.

**Films and music**
- WMA, AIFF, WavPack, APE and ALAC play in every browser. The server converts them once and keeps the result, up to 10 GB unless you change it.
- Films with 5.1 sound play with “Multichannel AAC”, and so do those with 10-bit H.264 pictures. Old subtitles have their Polish letters.
- The end of a session does not stop a film or music, and a place the server did not take is saved at the next pause.
- A disk that is spinning up does not hold up playing from the others.

**Visualizers**
- A calm mode without flashes, and a question before the first showing. In full screen AVS has the proportions it has in Winamp, and does not fill the graphics card's memory. Some of the project's own visualizers look new.

**Accounts and privacy**
- You stay signed in for 14 days without use, unless you tick “This is not my device”. Important changes in the panel ask for your password once more.
- CAPTCHA works on an ordinary WampServer, and its failure does not close the sign-in page.
- IP addresses are in the database only as digests. Questions to Filmweb can be switched off, and you can take yourself out of others' statistics.

**The page and the panel**
- The page takes the whole width of the window and loads several times faster on a weak line (Apache's modules `deflate` and `filter`).
- The panel does not lose unsaved changes, says whether saving worked, and writes more into the log. The cache cleans itself.
- Every message is either in Polish or in English, and with a keyboard or a remote you can see where you are.

**Installers**
- `start-stage-windows.bat` and `stop-stage-windows.bat` work again when clicked (in 1.1.0 and 1.2.0 they ended with an error).
- An interrupted installation can be finished, “Back” deletes nothing, and an uninstall takes only what the installer created.
- An update on Windows first checks whether the new version accepts the present settings. “Own domain” and “Through a VPS” really hide the version of PHP.
- Debian has the command `sudo media-server`, and a VPS finds a house whose address changes by itself. `media-server account-password` sets a new password. `COMMANDS.md` describes every command.

## 1.2.0 (26.12.2026)

**Films**
- A film in compatibility mode (mkv, avi, ts) ends when it should and offers the next episode. After every pause it starts with one press, and it lives through a short break in the network on what it has in store and plays on by itself. When it really cannot go on, it says why and has a “Try again” button.
- Changing the sound track works at once, and the picture, sound, subtitles and clock agree also after resuming and in old avi films.
- A film from the library starts where it was left, with a “From the beginning” button. The place is also saved after rewinding, on a pause and after the page is closed, and an unfinished film is the first one in “Continue watching”.
- A film, subtitles and a recording from a guest link do not break off after a few minutes of a pause or after a jump, and a playlist from a link goes to the next track by itself.
- wmv, mpg, vob, flv and similar files, and mp4 with a picture that the browser does not know, start in compatibility mode by themselves. An account without that mode sees what is missing.
- Pause on headphones, a remote and the lock screen steers the film when a film is on the screen. In full screen the keys work (space, arrows, F, M, and N for the next episode), and subtitles and the sound track can be changed.
- The film's window is as large as the screen allows, and the control bar is always visible.

**Music and the page**
- The queue plays exactly what the list shows: in the same order, with the same filters and search. Tracks in a folder now stand “In order”, like the files on the disk; another default can be chosen in the panel.
- Shuffling is chosen from a list with names, and switching it off plays on from the present track.
- The menu answers at once, also with a slow server, and “Back” returns to the same place of the page. The search is in the address, so it survives a refresh.
- “Back” on a phone closes an open window, the queue or a menu, and only then changes the folder.
- A long list no longer loses any part after an error or a change of the order, and the keyboard and the remote do not lose their place on it.
- An entry in the account's history and a copied link open that one track or film. An empty library says what it is waiting for and fills up by itself after the first scan.
- A window with typed tags or a cover asks before it drops the changes, and the address of a guest link does not disappear before it is copied.
- The arrows on the music's time bar move by 5 seconds, and long recordings have a clock with hours.
- A lost network and a new version of the page no longer cut the music or a film short.
- Signing in quickly on a slow connection no longer ends with a message about a wrong password.
- Of several tabs of one browser only one plays. When a phone takes the music over, only the device that was really playing stops.

**Visualizers**
- After the computer has slept or the graphics card has failed, the visualizer comes back by itself after a moment, on the same preset, and no preset disappears from the list because of it.
- Skipped presets can be brought back: the last row of the list of presets is for that. They also come back by themselves after an update of the page or after 30 days. The present lists of skipped presets are deleted, because they collected good presets too.
- A short break in the network does not cross presets out and does not forget your choice. When a visualizer does not load, the panel says why and has a “Try again” button.
- The padlock, the star and the ‹ › arrows concern the preset you see, also during a change and after another pack is chosen. Quick switching does not darken the screen.
- Auto with favourites only no longer plays one preset over and over after another pack is chosen, and in Geiss it also draws your own saved presets.
- “Favourites” always give the name of what is playing, and two stars added one after the other both stay.
- When the visualizers are opened for the first time, the page asks how to show them: some presets flash quickly, which can harm people with photosensitive epilepsy.
- Calm mode (the leaf on the visualizer's bar) stops the flashes in all visualizers. It switches itself on when the phone or the computer asks for less motion.
- MilkDrop and more than twenty other visualizers have the same speed on every screen as on an ordinary monitor. On a 120 and 144 Hz screen they played more than twice too fast.
- Shaders do not lose frames on 75–144 Hz screens, and on a phone that saves energy they do not blur the picture.
- Aurora Waves, Fractal Orb, Hex Globe, Shambhala and Trails Stream no longer stutter after a few minutes. Hex Globe runs smoothly.
- VoltViz: Cyber Matrix is no longer all white, Fireworks Show does not flood the screen with white, and the ball, the icons and the logo do not fall apart on a large screen. MS Defrag follows the beat all the time, and on a phone the texts do not lie on one another.
- Your own film in a visualizer stops when the panel is closed. A very large photo, for example a panorama, is shown smaller instead of not at all.
- AVS changes presets more smoothly and takes less of the graphics card's memory, so a phone and a television lose the picture less often.
- A damaged or malicious AVS preset no longer hangs the page: after a moment it is skipped, also when the browser had to be closed.
- AVS in full screen has the proportions it has in Winamp: pictures are not too large or cut, lines and dots have the right thickness, and texts the right size. Instead of `$(title)` you see the title and the time of the track. Some presets look different than before because of this.
- Mono recordings move the whole picture, and a damaged wav file no longer hangs the page.
- Titles on the tracker screens are complete (“Metallica - One”), also in Cyrillic and Greek, and always belong to the track that is playing. After 16 minutes of a recording the position moves on.
- A track without a cover shows a stand-in picture in the visualizers, and not the previous track's cover.
- Crystal Cathedral, Ocean of Light, Glitch Background, Psychedelic Skull, Cosmic Particles, Neon Wave and Bokeh Field are calmer for everybody.

**Debian**
- After an installation on a clean system the media server answers, and not Apache's default page. The second and every further change of access no longer switches that page on.
- Every change first finishes an installation that was not completed. A folder that the service cannot read is refused before the change, together with a ready command; so is a link to `/home`.
- When a change of access fails, a firewall switched on in that run goes off again, and the rules come back. The rule for SSH does not disappear even for a moment.
- A connection broken in the middle of a change of access takes the change back instead of leaving half of the old and half of the new. The certificate and Apache's files come back too.
- A change of access remembers additional ports, trust in the home network, a refusal of the firewall and fail2ban. A file with answers changes only what is in it.
- `ufw` rules that the owner added stay the owner's, also when the program is uninstalled. Docker and libvirt are no longer taken for the computer's firewall.
- Warnings are at the top of the window that asks for consent, and an internal route open to the network is an error, not a remark.
- After an installation from a clone, with port 80 taken, with little disk space or with a disk unplugged, every change that has nothing to do with it works. An unplugged disk does not take an update back either; `--status` shows which folder is missing.
- The installer's files corrected by hand survive an update, and the new version lies beside them with the ending `.new`. Your own addresses for fail2ban go into `/etc/fail2ban/jail.d/tryhackx-media.local`.
- The last five copies of the private configuration are kept, and the configuration itself is never written half-way.
- Running it without `sudo` no longer blocks the next runs. An older package for a newer server is refused.
- A release that did not work no longer takes the place of the spare one. Processed packs of visualizers stay in `/var/cache/tryhackx-media-server`, so the next update from a clone is shorter.

**Before updating**
- Refresh open tabs after the update: the page and the server must be of the same version.
- The settings `max_token_ttl_seconds`, `max_token_bytes` and `max_archive_entries` in the configuration file no longer do anything. They can be deleted; the `check` command says which of them are still there.

## 1.1.0 (26.12.2026)

**Music**
- A track that the browser does not know is skipped, and after a break in the network the music plays on by itself from the same second. The heart, the download and the counter always concern the track you hear.
- A page opened the next day does not start playing by itself: it waits for a press.

**Updates and copies**
- An update can be interrupted and finished later. Meanwhile the page says that the server is being updated and comes back by itself. A failed change in the wizard takes back only itself.
- An older package will no longer replace a newer installation, and when the database is not up to date, the page and the panel say so plainly.
- The encrypted copy of the settings, keys and database works with MySQL and MariaDB, on Windows and on Debian. The new guide `BACKUP.md` leads from a copy to a working server.

**Windows**
- The installation works on an account with a Polish letter in its name. The service stops in a few seconds, also during a film, and the reason why it does not start is in `logs\supervisor.log`.
- The nightly run waits for the database when the computer has only just woken up.

**The panel and the page**
- On MariaDB 10.5–10.9 folders and the search open, and a guest link does not expire after its first use. Make links created there earlier anew.
- “Save” in the Security section no longer deletes the public key of the protection against robots. **Check that section after the update:** if the key has disappeared before, type it in again.
- The link to the sign-in page can no longer take you to a foreign site after signing in.
- On Debian, thumbnails of films and covers of tracks are made.
- One broken file in a pack of visualizers costs only itself, and not all presets.

## 1.0.1 (26.12.2026)

- Four VoltViz visualizers (Aurora Waves, Glow Sphere, Particles Stream, Inside Quantum) left the public version, because it is not known where their shaders come from. Whoever has the files puts them in `frontend/vendor/voltviz-extra/` before building.
- Your own packs of presets, textures and icons go to `frontend/vendor/`. The list of folders is in `FRONTEND.md`.
- Two installations on one database server no longer hold up each other's scanning of the library.
- A newer Vite (8.3.8). It closes a hole in the development mode; the built page was not affected.
- Shorter guides.

## 1.0.0 (13.11.2026)

The first public release.

- A library of films, series and music from the disks of a home computer or a server, in the browser, also on a phone.
- Playing straight from the file, and when the browser cannot do something, conversion on the fly with FFmpeg; subtitles from the file and from outside it.
- A queue and a music player, playlists, ratings, hearts, continue watching, music visualizers.
- Accounts for the household, groups with permissions, a code from the phone, guest links with an expiry date, downloading single files and ZIP packages.
- A setup wizard for Windows (WampServer) and an installer for Debian 13, both also for updates.

Requirements: Python 3.11 or newer, PHP 8.1 or newer, MySQL 8.0.19 or MariaDB 10.5.2 or newer, Apache 2.4, FFmpeg.

Known limits: the paid Font Awesome Pro icons and the packs of presets are not part of the project. Without them the free icons and the built-in visualizers work.
