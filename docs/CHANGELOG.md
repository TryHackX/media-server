# Dziennik zmian

Najwyżej kilkanaście linii na wydanie: co zauważy użytkownik i co trzeba zrobić przy aktualizacji.

## Niewydane

## 1.2.0 (26.12.2026)

**Filmy**
- Film w trybie zgodnym (mkv, avi, ts) kończy się, kiedy trzeba, i proponuje następny odcinek. Po każdej pauzie rusza po jednym naciśnięciu, a krótką przerwę w sieci przechodzi na zapasie i sam gra dalej. Gdy naprawdę nie da się grać dalej, mówi dlaczego i ma przycisk „Spróbuj ponownie”.
- Zmiana ścieżki dźwiękowej działa od razu, a obraz, dźwięk, napisy i zegar zgadzają się także po wznowieniu i w starych filmach avi.
- Film z biblioteki rusza tam, gdzie go przerwano, z przyciskiem „Od początku”. Miejsce zapisuje się też po cofnięciu, przy pauzie i po zamknięciu strony, a przerwany film jest pierwszy w „Kontynuuj”.
- Film, napisy i nagranie z linku dla gościa nie urywają się po kilku minutach pauzy albo przewinięciu, a playlista z linku sama przechodzi do następnego utworu.
- Pliki wmv, mpg, vob, flv i podobne, a także mp4 z obrazem, którego przeglądarka nie zna, ruszają same w trybie zgodnym. Konto bez tego trybu widzi, czego brakuje.

**Muzyka i strona**
- Kreator Windows: gdy zmiana się nie uda albo zamkniesz okno w połowie, wracają pliki Apache, prywatna konfiguracja i certyfikat sprzed tej jednej zmiany. Wcześniejsze, udane zmiany z tego samego okna zostają.
- Aktualizacja na Windows pobiera paczki Pythona, zanim cokolwiek zatrzyma. Przerwaną da się dokończyć: kreator sam to zaproponuje przy następnym uruchomieniu, a ekran stanu powie, czego brakuje w bazie.
- W czasie aktualizacji strona pisze „Trwa aktualizacja serwera” i sama wraca, gdy serwer ruszy.
- Ze starszej paczki nie da się już zaktualizować nowszej instalacji.
- Strona końcowa kreatora nie mówi „Serwer działa”, gdy sprawdzenie wykazało kłopot.
- `scripts\stop-stage-windows.bat` zatrzymuje usługę także wtedy, gdy ta właśnie wstaje, i nie rusza zadania z innego folderu.
- Gdy usługa na Windows nie wstaje, powód jest w `logs\supervisor.log`.
- Zatrzymanie serwera trwa najwyżej kilka sekund, także w czasie filmu.
- Instalacja na Windows działa także na koncie z polską literą w nazwie, na przykład Łukasz albo Użytkownik.
- `python scripts\install.py` pyta o muzykę i filmy osobno i wystarczy mu jedna biblioteka. Zła ścieżka, zła nazwa biblioteki albo brak internetu to jedno zdanie, a nie ślad błędu.
- Nocny przebieg czeka na bazę, gdy komputer dopiero wstał, i zgłasza błąd, gdy po aktualizacji WampServera zniknie jego wersja PHP.
- Debian: gdy zmiana sposobu dostępu się nie uda, zapora włączona w tym przebiegu gaśnie, a reguły wracają. Reguła dla SSH nie znika nawet na chwilę.
- Debian: zerwane połączenie w połowie zmiany dostępu cofa ją, zamiast zostawiać pół starego i pół nowego. Wraca też certyfikat i pliki Apache.
- Debian: zmiana dostępu pamięta dodatkowe porty, zaufanie do sieci domowej, odmowę zapory i fail2ban. Plik odpowiedzi zmienia tylko to, co w nim jest.
- Debian: reguły `ufw`, które właściciel dodał sam, zostają jego także przy odinstalowaniu. Docker i libvirt nie uchodzą już za zaporę komputera.
- Debian: ostrzeżenia widać na górze okna zgody, a trasa wewnętrzna otwarta dla sieci jest błędem, nie uwagą.
- Debian: po instalacji z klona, przy zajętym porcie 80, małej ilości miejsca albo odłączonym dysku działa każda zmiana, której to nie dotyczy. Odłączony dysk nie cofa też aktualizacji; `--status` pokazuje, którego folderu brakuje.
- Debian: po instalacji na czystym systemie odpowiada serwer multimediów, a nie domyślna strona Apache. Druga i kolejna zmiana dostępu już jej nie włącza.
- Debian: niedokończoną instalację każda zmiana najpierw dokańcza. Folder, którego usługa nie może czytać, jest odrzucany przed zmianą, razem z gotowym poleceniem; dowiązanie do `/home` też.
- Debian: pliki instalatora poprawione ręcznie przeżywają aktualizację, a nowa wersja leży obok z końcówką `.new`. Własne adresy dla fail2ban wpisuje się w `/etc/fail2ban/jail.d/tryhackx-media.local`.
- Debian: zostaje pięć ostatnich kopii prywatnej konfiguracji, a sama konfiguracja nigdy nie jest zapisana w połowie.
- Debian: uruchomienie bez `sudo` nie blokuje już następnych. Starsza paczka na nowszy serwer jest odrzucana.
- Debian: wydanie, które nie zadziałało, nie zajmuje już miejsca zapasowego. Przerobione paczki wizualizacji zostają w `/var/cache/tryhackx-media-server`, więc kolejna aktualizacja z klona trwa krócej.
- Aktualizację bazy można przerwać i powtórzyć: program czeka tak długo, jak trzeba, zapisuje każdy krok i po przerwie rusza od następnego. Komunikat podaje, na czym stanęło.
- Pakiet starszy niż baza jest odrzucany z numerami obu wersji. Gdy baza nie jest zaktualizowana, strona i panel mówią to wprost.
- „Zapisz” w sekcji Bezpieczeństwo nie kasuje już klucza publicznego ochrony przed robotami. Po aktualizacji sprawdź tę sekcję: jeśli klucz zniknął wcześniej, wpisz go jeszcze raz.
- Link do strony logowania nie przeniesie już po zalogowaniu na obcą stronę.
- Na Debianie powstają miniatury filmów i okładki utworów: brakowało folderu na nie.
- Gdy usługa serwera nie działa, panel mówi to wprost.
- Zaszyfrowana kopia ustawień, kluczy i bazy powstaje teraz także przy MariaDB i na Debianie, i nie gubi plików o tej samej nazwie. Nowy poradnik `BACKUP.md` prowadzi od kopii do działającego serwera, także po nieudanej aktualizacji.
- Skrypt wydania na Debianie sam kopiuje bazę przed migracjami.
- Budowanie strony na Debianie 13 (Node 20) nie gubi już własnych paczek MilkDropa.
- Jeden zepsuty plik w paczce nie usuwa już wszystkich presetów ani nie zawiesza budowania: jest pomijany i wypisany w `frontend/.cache/.../failed.txt`. Zapamiętane konwersje zostają po `npm ci`. `MEDIA_BUILD_STRICT=1` zatrzymuje budowanie, gdy z całej paczki nic nie zostało.
- Obrazki paczek AVS mają adres zależny od treści, więc po podmianie przeglądarka bierze nowy. Obrazek z paczki wygrywa z wbudowanym o tej samej nazwie.
- `npm run dev` i `npm run preview` zniknęły, bo pokazywały stronę bez serwera.
- Muzyka przeskakuje plik, którego przeglądarka nie zna, a po przerwie w sieci sama gra dalej od tej samej sekundy. Serce, pobieranie i licznik dotyczą zawsze utworu, który słychać.
- Kolejka gra dokładnie to, co pokazuje lista: w tej samej kolejności, z tymi samymi filtrami i wyszukiwaniem. Utwory w folderze stoją teraz „Po kolei”, jak pliki na dysku; inne ustawienie domyślne wybiera się w panelu.
- Losowanie wybiera się z listy z nazwami, a jego wyłączenie gra dalej od bieżącego utworu.
- Menu reaguje od razu, także przy wolnym serwerze, a „Wstecz” wraca w to samo miejsce strony. Wyszukiwanie jest w adresie, więc przetrwa odświeżenie.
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

**Aktualizacja**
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
