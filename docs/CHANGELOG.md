# Dziennik zmian

Najwyżej kilkanaście linii na wydanie: co zauważy użytkownik i co trzeba zrobić przy aktualizacji.

## Niewydane

## 1.3.0 (26.12.2026)

**Przed aktualizacją**
- Zrób kopię bazy i zaktualizuj stronę, PHP i serwer razem (instalator robi to sam). Po aktualizacji każdy zaloguje się raz od nowa, także na telewizorze.
- Dzienniki Apache nie dostają już kluczy linków dla gości. Przy własnym pliku Apache skopiuj trzy linie sprzed `CustomLog` z `deploy/apache/media-vhost.conf.example` i skasuj stare dzienniki.
- Po pierwszym skanie program raz czyta od nowa opisy całej biblioteki, w nocy, najwyżej dwie godziny na noc. Oceny zgubione po dawnych zmianach nazw pokaże polecenie `join-moved`.

**Biblioteka**
- Zmiana nazwy albo miejsca pliku i folderu nie odcina już ocen, playlist, postępu ani linków dla gości. Folder zdjęty z listy i dodany z powrotem wraca ze wszystkim, co miał.
- Szukanie, filtry i kolejka z góry biblioteki obejmują wszystkie dyski, a „zolw” znajduje „Żółw”.
- Jeden dziwny plik, folder bez praw albo odłączony dysk nie zatrzymuje skanu ani odczytu opisów. Panel mówi, co zostało pominięte i dlaczego.

**Filmy i muzyka**
- WMA, AIFF, WavPack, APE i ALAC grają w każdej przeglądarce. Serwer zamienia je raz i trzyma gotowe, domyślnie do 10 GB.
- Grają filmy z dźwiękiem 5.1 przy „Wielokanałowy AAC” i z 10-bitowym obrazem H.264, a stare napisy mają polskie litery.
- Koniec sesji nie zatrzymuje filmu ani muzyki, a miejsce, którego serwer nie przyjął, zapisuje się przy następnej pauzie.
- Dysk, który się rozkręca, nie wstrzymuje odtwarzania z innych.

**Wizualizacje**
- Tryb łagodny bez błysków i pytanie przed pierwszym pokazem. AVS ma na pełnym ekranie proporcje jak w Winampie i nie zapełnia pamięci karty. Nowy wygląd kilku własnych wizualizacji.

**Konta i prywatność**
- Zalogowanie trwa 14 dni bez używania, chyba że zaznaczysz „To nie jest moje urządzenie”. Ważne zmiany w panelu pytają jeszcze raz o Twoje hasło.
- CAPTCHA działa na zwykłym WampServerze, a jej awaria nie zamyka logowania.
- Adresy IP są w bazie tylko jako skrót. Pytania do Filmwebu można wyłączyć, a siebie wyjąć ze statystyk innych.

**Strona i panel**
- Strona zajmuje całą szerokość okna i wczytuje się kilka razy szybciej na słabym łączu (moduły Apache `deflate` i `filter`).
- Panel nie gubi niezapisanych zmian, mówi, czy zapis się udał, i zapisuje więcej w dzienniku. Pamięć podręczna sprząta się sama.
- Wszystkie komunikaty są po polsku albo po angielsku, a z klawiatury i pilota widać, gdzie się stoi.

**Instalatory**
- Pliki `start-stage-windows.bat` i `stop-stage-windows.bat` znowu działają po kliknięciu (w 1.1.0 i 1.2.0 kończyły się błędem).
- Przerwaną instalację można dokończyć, „Wstecz” niczego nie kasuje, a odinstalowanie zabiera tylko to, co instalator założył.
- Aktualizacja na Windows najpierw sprawdza, czy nowa wersja przyjmie obecne ustawienia. Tryby „Własna domena” i „Przez VPS” naprawdę ukrywają wersję PHP.
- Debian ma polecenie `sudo media-server`, a VPS sam znajduje dom ze zmiennym adresem. Nowe hasło ustawia `media-server account-password`. Wszystkie polecenia opisuje `COMMANDS.md`.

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
