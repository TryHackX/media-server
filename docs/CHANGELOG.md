# Changes

A dozen lines or so for each release: what a user will notice, and what has to be done when updating. Releases before 1.3.0 are described in Polish.

## Unreleased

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

**Filmy**
- Film w trybie zgodnym (mkv, avi, ts) kończy się, kiedy trzeba, i proponuje następny odcinek. Po każdej pauzie rusza po jednym naciśnięciu, a krótką przerwę w sieci przechodzi na zapasie i sam gra dalej. Gdy naprawdę nie da się grać dalej, mówi dlaczego i ma przycisk „Spróbuj ponownie”.
- Zmiana ścieżki dźwiękowej działa od razu, a obraz, dźwięk, napisy i zegar zgadzają się także po wznowieniu i w starych filmach avi.
- Film z biblioteki rusza tam, gdzie go przerwano, z przyciskiem „Od początku”. Miejsce zapisuje się też po cofnięciu, przy pauzie i po zamknięciu strony, a przerwany film jest pierwszy w „Kontynuuj”.
- Film, napisy i nagranie z linku dla gościa nie urywają się po kilku minutach pauzy albo przewinięciu, a playlista z linku sama przechodzi do następnego utworu.
- Pliki wmv, mpg, vob, flv i podobne, a także mp4 z obrazem, którego przeglądarka nie zna, ruszają same w trybie zgodnym. Konto bez tego trybu widzi, czego brakuje.
- Pauza na słuchawkach, pilocie i ekranie blokady steruje filmem, gdy film jest na ekranie. W pełnym ekranie działają klawisze (spacja, strzałki, F, M, a N to następny odcinek) i da się zmienić napisy oraz ścieżkę dźwięku.
- Okno filmu jest tak duże, jak pozwala ekran, a pasek sterowania zawsze widać.

**Muzyka i strona**
- Kolejka gra dokładnie to, co pokazuje lista: w tej samej kolejności, z tymi samymi filtrami i wyszukiwaniem. Utwory w folderze stoją teraz „Po kolei”, jak pliki na dysku; inne ustawienie domyślne wybiera się w panelu.
- Losowanie wybiera się z listy z nazwami, a jego wyłączenie gra dalej od bieżącego utworu.
- Menu reaguje od razu, także przy wolnym serwerze, a „Wstecz” wraca w to samo miejsce strony. Wyszukiwanie jest w adresie, więc przetrwa odświeżenie.
- „Wstecz” w telefonie zamyka otwarte okno, kolejkę albo menu, a dopiero potem zmienia folder.
- Długa lista nie gubi już żadnej części po błędzie albo zmianie sortowania, a klawiatura i pilot nie tracą na niej miejsca.
- Pozycja z historii konta i skopiowany link otwierają ten jeden utwór albo film. Pusta biblioteka mówi, na co czeka, i sama się wypełnia po pierwszym skanie.
- Okno z wpisanymi tagami albo okładką pyta, zanim porzuci zmiany, a adres linku dla gościa nie znika przed skopiowaniem.
- Strzałki na pasku czasu muzyki przewijają o 5 sekund, a długie nagrania mają zegar z godzinami.
- Brak sieci i nowa wersja strony nie ucinają już muzyki ani filmu.
- Szybkie zalogowanie na wolnym łączu nie kończy się już komunikatem o złym haśle.
- Z kilku kart tej samej przeglądarki gra jedna. Przejęcie muzyki przez telefon zatrzymuje tylko urządzenie, które naprawdę grało.

**Wizualizacje**
- Po uśpieniu komputera albo awarii karty graficznej wizualizacja wraca sama po chwili, na tym samym presecie, i żaden preset nie znika przez to z listy.
- Pominięte presety można przywrócić: służy do tego ostatni wiersz listy presetów. Wracają też same po aktualizacji strony albo po 30 dniach. Dotychczasowe listy pominiętych są kasowane, bo zbierały też dobre presety.
- Krótka przerwa w sieci nie skreśla presetów i nie zapomina wyboru. Gdy wizualizacja się nie wczyta, panel mówi dlaczego i ma przycisk „Spróbuj ponownie”.
- Kłódka, gwiazdka i strzałki ‹ › dotyczą presetu, który widać, także w trakcie zmiany i po zmianie paczki. Szybkie przełączanie nie przyciemnia ekranu.
- „Auto, tylko ulubione” nie gra już w kółko jednego presetu po zmianie paczki, a w Geissie losuje także Twoje zapisane presety.
- „Ulubione” zawsze podają nazwę tego, co gra, a dwie gwiazdki dodane jedna po drugiej zostają obie.
- Przy pierwszym otwarciu wizualizacji strona pyta, jak je pokazywać: część presetów szybko błyska, co może zaszkodzić osobom z padaczką światłoczułą.
- Tryb łagodny (listek na pasku wizualizacji) zatrzymuje błyski we wszystkich wizualizacjach. Włącza się sam, gdy telefon lub komputer prosi o mniej ruchu.
- MilkDrop i ponad dwadzieścia innych wizualizacji mają na każdym ekranie to samo tempo, co na zwykłym monitorze. Na ekranie 120 i 144 Hz grały ponad dwa razy za szybko.
- Shadery nie gubią klatek na ekranach 75–144 Hz, a na telefonie z oszczędzaniem energii nie rozmywają obrazu.
- Aurora Waves, Fractal Orb, Hex Globe, Shambhala i Trails Stream nie szarpią już po kilku minutach. Hex Globe działa płynnie.
- VoltViz: Cyber Matrix nie jest już cały biały, Fireworks Show nie zalewa ekranu bielą, a kula, ikony i logo nie rozsypują się na dużym ekranie. MS Defrag reaguje na rytm przez cały czas, a na telefonie napisy nie nachodzą na siebie.
- Własny film w wizualizacji staje po zamknięciu panelu. Bardzo duże zdjęcie, na przykład panorama, pokazuje się zmniejszone, zamiast nie pokazać się wcale.
- AVS zmienia presety płynniej i zajmuje mniej pamięci karty graficznej, więc telefon i telewizor rzadziej tracą obraz.
- Uszkodzony albo złośliwy preset AVS nie zawiesi już strony: po chwili jest pomijany, także wtedy, gdy trzeba było zamknąć przeglądarkę.
- AVS na pełnym ekranie ma proporcje jak w Winampie: obrazki nie są za duże ani ucięte, linie i kropki mają właściwą grubość, a napisy właściwą wielkość. Zamiast `$(title)` widać tytuł i czas utworu. Część presetów wygląda przez to inaczej niż dotąd.
- Nagrania mono poruszają cały obraz, a uszkodzony plik wav nie zawiesza już strony.
- Tytuły na ekranach trackerów są całe („Metallica - One”), także cyrylicą i po grecku, i zawsze dotyczą utworu, który gra. Po 16 minutach nagrania pozycja idzie dalej.
- Utwór bez okładki pokazuje w wizualizacjach obrazek zastępczy, a nie okładkę poprzedniego.
- Kryształowa katedra, Ocean światła, Glitch Background, Psychedelic Skull, Cosmic Particles, Neon Wave i Pole bokeh są spokojniejsze u wszystkich.

**Debian**
- Po instalacji na czystym systemie odpowiada serwer multimediów, a nie domyślna strona Apache. Druga i kolejna zmiana dostępu już jej nie włącza.
- Niedokończoną instalację każda zmiana najpierw dokańcza. Folder, którego usługa nie może czytać, jest odrzucany przed zmianą, razem z gotowym poleceniem; dowiązanie do `/home` też.
- Gdy zmiana sposobu dostępu się nie uda, zapora włączona w tym przebiegu gaśnie, a reguły wracają. Reguła dla SSH nie znika nawet na chwilę.
- Zerwane połączenie w połowie zmiany dostępu cofa ją, zamiast zostawiać pół starego i pół nowego. Wraca też certyfikat i pliki Apache.
- Zmiana dostępu pamięta dodatkowe porty, zaufanie do sieci domowej, odmowę zapory i fail2ban. Plik odpowiedzi zmienia tylko to, co w nim jest.
- Reguły `ufw`, które właściciel dodał sam, zostają jego także przy odinstalowaniu. Docker i libvirt nie uchodzą już za zaporę komputera.
- Ostrzeżenia widać na górze okna zgody, a trasa wewnętrzna otwarta dla sieci jest błędem, nie uwagą.
- Po instalacji z klona, przy zajętym porcie 80, małej ilości miejsca albo odłączonym dysku działa każda zmiana, której to nie dotyczy. Odłączony dysk nie cofa też aktualizacji; `--status` pokazuje, którego folderu brakuje.
- Pliki instalatora poprawione ręcznie przeżywają aktualizację, a nowa wersja leży obok z końcówką `.new`. Własne adresy dla fail2ban wpisuje się w `/etc/fail2ban/jail.d/tryhackx-media.local`.
- Zostaje pięć ostatnich kopii prywatnej konfiguracji, a sama konfiguracja nigdy nie jest zapisana w połowie.
- Uruchomienie bez `sudo` nie blokuje już następnych. Starsza paczka na nowszy serwer jest odrzucana.
- Wydanie, które nie zadziałało, nie zajmuje już miejsca zapasowego. Przerobione paczki wizualizacji zostają w `/var/cache/tryhackx-media-server`, więc kolejna aktualizacja z klona trwa krócej.

**Przed aktualizacją**
- Odśwież otwarte karty po aktualizacji: strona i serwer muszą być z tej samej wersji.
- Ustawienia `max_token_ttl_seconds`, `max_token_bytes` i `max_archive_entries` z pliku konfiguracji nic już nie robią. Można je usunąć; polecenie `check` podaje, które jeszcze tam są.

## 1.1.0 (26.12.2026)

**Muzyka**
- Utwór, którego przeglądarka nie zna, jest przeskakiwany, a po przerwie w sieci muzyka sama gra dalej od tej samej sekundy. Serce, pobieranie i licznik dotyczą zawsze utworu, który słychać.
- Strona otwarta następnego dnia nie zaczyna grać sama: czeka na naciśnięcie.

**Aktualizacja i kopie**
- Aktualizację można przerwać i dokończyć. Strona pisze wtedy „Trwa aktualizacja serwera” i sama wraca. Nieudana zmiana w kreatorze cofa tylko siebie.
- Starsza paczka nie zastąpi już nowszej instalacji, a gdy baza nie jest zaktualizowana, strona i panel mówią to wprost.
- Zaszyfrowana kopia ustawień, kluczy i bazy działa z MySQL i MariaDB, na Windows i na Debianie. Nowy poradnik `BACKUP.md` prowadzi od kopii do działającego serwera.

**Windows**
- Instalacja działa na koncie z polską literą w nazwie. Usługa zatrzymuje się w kilka sekund, także w czasie filmu, a powód, dla którego nie wstaje, jest w `logs\supervisor.log`.
- Nocny przebieg czeka na bazę, gdy komputer dopiero wstał.

**Panel i strona**
- Na MariaDB 10.5–10.9 otwierają się foldery i wyszukiwarka, a link dla gościa nie wygasa po pierwszym użyciu. Linki utworzone tam wcześniej zrób od nowa.
- „Zapisz” w sekcji Bezpieczeństwo nie kasuje już klucza publicznego ochrony przed robotami. **Po aktualizacji sprawdź tę sekcję:** jeśli klucz zniknął wcześniej, wpisz go jeszcze raz.
- Link do strony logowania nie przeniesie już po zalogowaniu na obcą stronę.
- Na Debianie powstają miniatury filmów i okładki utworów.
- Jeden zepsuty plik w paczce wizualizacji kosztuje tylko siebie, a nie wszystkie presety.

## 1.0.1 (26.12.2026)

- Cztery wizualizacje VoltViz (Aurora Waves, Glow Sphere, Particles Stream, Inside Quantum) wyszły z publicznej wersji, bo nie wiadomo, skąd pochodzą ich shadery. Kto ma te pliki, kładzie je przed budowaniem w `frontend/vendor/voltviz-extra/`.
- Własne paczki presetów, tekstur i ikon wkłada się samemu do `frontend/vendor/`. Spis folderów jest w `FRONTEND.md`, rozdział „Własne paczki”.
- Dwie instalacje na jednym serwerze bazy nie wstrzymują już sobie nawzajem skanowania biblioteki.
- Nowsze Vite (8.3.8). Naprawia lukę w trybie deweloperskim; zbudowanej strony nie dotyczyła.
- Krótsze poradniki.

## 1.0.0 (13.11.2026)

Pierwsze publiczne wydanie.

- Biblioteka filmów, seriali i muzyki z dysków domowego komputera albo serwera, w przeglądarce, także na telefonie.
- Odtwarzanie wprost z pliku, a gdy przeglądarka czegoś nie umie, zamiana w locie przez FFmpeg; napisy z pliku i spoza niego.
- Kolejka i odtwarzacz muzyki, playlisty, oceny, serca, dalsze oglądanie, wizualizacje muzyki.
- Konta domowników, grupy z uprawnieniami, kod z telefonu, linki dla gości z terminem ważności, pobieranie pojedynczych plików i paczek ZIP.
- Kreator instalacji dla Windows (WampServer) i instalator dla Debiana 13, oba także do aktualizacji.

Wymagania: Python 3.11 lub nowszy, PHP 8.1 lub nowszy, MySQL 8.0.19 albo MariaDB 10.5.2 lub nowsza, Apache 2.4, FFmpeg.

Znane ograniczenia: płatne ikony Font Awesome Pro i paczki presetów nie są częścią projektu. Bez nich działają darmowe ikony i wbudowane wizualizacje.
