# Instalacja na Windows

Serwer działa w WampServerze: Apache pokazuje stronę i oddaje pliki, a obok pracuje własna usługa.
Zwykle wystarczy **kreator**. Na końcu są te same kroki jako polecenia, dla kogoś, kto woli zrobić
to sam.

## Instalacja kreatorem

### Zanim zaczniesz

1. **WampServer 64-bit** (Apache 2.4, PHP 8.1 lub nowszy, MySQL 8.0.19 albo MariaDB 10.5.2 lub
   nowsze) razem z pakietami Visual C++, o które prosi. Uruchom go raz: ikona ma być zielona.
2. **Python 3.11 do 3.14** i **FFmpeg** mogą poczekać: gdy ich nie ma, kreator pokaże przycisk
   „Zainstaluj (winget)”, link do strony albo pozwoli wskazać `ffmpeg.exe`.
3. **Program**, jedną z dwóch dróg:
   - **Paczka wydania** `TryHackX-Media-Server-<wersja>-windows.zip` ze strony *Releases*. Przed
     rozpakowaniem otwórz właściwości pliku i zaznacz „Odblokuj”. Strona jest już zbudowana.
   - **Klon z GitHuba.** Kreator zbuduje stronę sam, przy każdej instalacji i aktualizacji. Potrzebny
     jest Node.js (20.19 albo 22.12 lub nowszy), który kreator też zaproponuje. Własne paczki
     (presety, tekstury, Font Awesome Pro) połóż wcześniej w `frontend\vendor`, jak opisuje
     `FRONTEND.md`.

Bez gita zainstaluj go najpierw, a potem **otwórz nowe okno PowerShella**, bo stare go nie widzi:

```powershell
winget install --id Git.Git -e
```

W folderze, w którym ma leżeć klon:

```powershell
git clone https://github.com/TryHackX/media-server.git
.\media-server\Zainstaluj.cmd
```

### Uruchomienie

Kliknij dwa razy **`Zainstaluj.cmd`** i zatwierdź pytanie o uprawnienia administratora. **Konto, które
je zatwierdza, staje się właścicielem instalacji:** na nim działają zadania w Harmonogramie i tylko
ono, SYSTEM oraz administratorzy czytają prywatną konfigurację. Musi też widzieć foldery z mediami.

| Polecenie | Co robi |
|---|---|
| `Zainstaluj.cmd` | instalacja, a gdy serwer już jest: zmiana ustawień |
| `Install.cmd` | to samo po angielsku |
| `Zainstaluj.cmd -DryRun` | próba: cała droga, ale każda zmiana jest tylko opisana |
| `Zainstaluj.cmd -DryRun -AnswerFile installer\examples\answers-vps.json` | próba bez okna, z odpowiedziami z pliku |

### Strony kreatora

| Strona | O co pyta |
|---|---|
| Powitanie | język |
| Wymagania | nic: pokazuje, czego brakuje, i proponuje naprawę |
| Miejsce instalacji | nowy folder (domyślnie `C:\TryHackX\MediaServer`) albo praca z tego |
| Baza danych | serwer z WampServera, konto administratora, nazwa bazy i konta programu |
| Foldery z mediami | co najmniej jeden: muzyka, filmy albo mieszany |
| Dostęp | jeden z czterech sposobów, niżej |
| Administrator | nazwa, e-mail (niekonieczny), hasło (co najmniej 12 znaków) |
| Podsumowanie | **każda zmiana**, zanim się stanie, i opcje do odznaczenia |
| Wykonanie | kroki i dziennik na żywo; po błędzie „Spróbuj ponownie” |
| Gotowe | adresy serwera |

### Cztery sposoby dostępu

| Sposób | Kto wejdzie | Co ustawia kreator |
|---|---|---|
| **Tylko ten komputer** | ta maszyna, `http://localhost/` | Apache odpowiada tylko sobie |
| **Sieć domowa** | urządzenia w domu, `http://192.168.x.x/` | port 80 dla sieci lokalnej; hasło idzie bez szyfrowania |
| **Własna domena** | internet, wprost | porty 80 i 443, Twój certyfikat (na początek może być tymczasowy) |
| **Przez VPS** | internet, a adres domowy zostaje ukryty | port 443 tylko dla VPS, własny certyfikat domu i folder `runtime\vps-bundle` z plikami i instrukcją dla VPS |

Pod `http://localhost/` jest odtąd ten serwer, więc strona startowa WampServera i projekty z `www`
przestają się tam otwierać, dopóki go nie odinstalujesz. Routera, DNS ani VPS kreator nie ustawia,
ale mówi, co wpisać. Co który sposób oznacza dla bezpieczeństwa, opisuje `PUBLIC-EXPOSURE.md`.

### Co kreator zmienia

- **Folder instalacji**: kopia programu, dostępna tylko dla administratorów, SYSTEM i Twojego konta,
  bo leży w nim kod, który Apache wykonuje z uprawnieniami systemu.
- **`config\config.local.toml`**: prywatna konfiguracja z losowym kluczem i hasłem bazy.
- **Baza**: nowa baza i konto, które może w niej tylko czytać i zapisywać. Tabele zakłada konto
  administratora bazy; jego hasło nie jest nigdzie zapisywane.
- **WampServer**: własny plik w `alias\`, `DocumentRoot` hosta `localhost` w `httpd-vhosts.conf`,
  brakujące moduły w `httpd.conf`, a przy dostępie z internetu ukrycie wersji Apache i PHP. Każdy plik ma
  kopię w `backups\installer\`, a gdy `httpd -t` je odrzuci, wszystkie wracają.
- **Zapora**: reguły w grupie „TryHackX Media Server”. Ogólne reguły „Apache HTTP Server”, które
  wpuszczają każdego, wyłącza za Twoją zgodą; wracają po odinstalowaniu.
- **Harmonogram zadań**: `TryHackX Media Transfer Stage` pilnuje usługi, a `TryHackX Media Maintenance`
  co noc o 4:15 szuka nowych plików.
- **Usługi WampServera** (opcja): start razem z Windows. Inaczej po restarcie komputera serwer milczy,
  dopóki ktoś nie włączy WampServera.

Pierwsze indeksowanie rusza w tle zaraz po instalacji. Duża biblioteka może zająć godziny; postęp
widać w `logs\maintenance.log` i w panelu, w dziale „Indeksowanie”.

### Zmiana ustawień, aktualizacja, odinstalowanie

Uruchom `Zainstaluj.cmd` jeszcze raz. Kreator pokaże stan serwera i działania:

- **Foldery z mediami.** „Zmień ścieżkę…” to ta sama biblioteka w nowym miejscu, z ocenami i historią.
  Folder zdjęty z listy znika ze strony, a dodany ponownie wraca ze wszystkim. Z panelu w przeglądarce
  folderów nie da się zmienić, żeby przejęte konto administratora nie wystawiło całego dysku.
- **Sposób dostępu**, także wymiana certyfikatu domu.
- **Dodaj administratora**: też wyjście, gdy ktoś zapomni hasła.
- **Aktualizacja**: z nowej paczki albo z klona po `git pull`. Nowa wersja najpierw czyta obecne
  ustawienia; gdy ich nie przyjmuje, kreator mówi, co poprawić, a serwer działa dalej. Przed zmianą bazy
  powstaje jej kopia w `backups\database` (zostają trzy najnowsze). Do końca aktualizacji strona pokazuje
  „Trwa aktualizacja serwera”.
- **Napraw**: środowisko, zadania, uprawnienia, plik Apache i zapora od nowa.
- **Odinstaluj**: cofa zmiany kreatora. O pamięć podręczną, konfigurację, kopie bazy i samą bazę pyta
  osobno, a podsumowanie mówi, co zostaje. Filmów i muzyki nie dotyka nigdy.

Instalację zrobioną poleceniami kreator też rozpozna i niczego w niej nie zmieni, dopóki nie wybierzesz
działania.

### Gdy coś pójdzie nie tak

- **Dziennik** każdego uruchomienia: `%TEMP%\tryhackx-media-setup-<data>.log`, bez haseł.
- **Instalacja stanęła w połowie:** uruchom `Zainstaluj.cmd` jeszcze raz z tej samej paczki, a kreator
  zaproponuje dokończenie w tym samym folderze.
- **Aktualizacja stanęła w połowie:** „Spróbuj ponownie” albo kreator jeszcze raz z folderu nowej
  wersji. „Napraw” jej nie dokończy, bo nie zmienia bazy. Kopię bazy przywraca `BACKUP.md`.
- **„Apache odrzucił nową konfigurację”:** pliki WampServera już wróciły. Komunikat cytuje `httpd -t`;
  zwykle to błąd, który był w `httpd.conf` wcześniej.
- **Port 80 zajęty:** kreator mówi, przez który program. Zajęty port 443 przeszkadza tylko własnej
  domenie i VPS.
- **Inne urządzenia się nie łączą:** „Anuluj” w dawnym pytaniu Windows o Apache założyło reguły, które go
  blokują. Kreator pokazuje je na podsumowaniu i wyłącza za zgodą.
- **Sieć domowa nie działa na laptopie:** reguła dotyczy sieci prywatnych. Gdy Windows uważa domową
  sieć za publiczną, zmień jej profil w Ustawieniach.
- **Dysk sieciowy:** litery takiej jak `Z:\` usługa w tle nie widzi. Folder `\\serwer\udział` zadziała
  tylko wtedy, gdy otwiera się bez logowania; kreator to sprawdza.
- **Usługa nie wstaje:** powód jest w `logs\supervisor.log`.
- **Folder serwera skasowany ręcznie:** Apache może nie wstać. Uruchom kreator z dowolnej paczki,
  a zaproponuje sprzątanie.

## Instalacja ręczna

Te same kroki jako polecenia. Wklejaj je w **PowerShellu uruchomionym jako administrator**, w folderze
programu, na przykład `C:\TryHackX\MediaServer` (nie w `C:\wamp64\www`). Zamiast `apache2.4.x`,
`php8.x.y` i `mysql8.x.y` wpisz wersje, które masz w `C:\wamp64\bin`.

### 1. Wymagania

WampServer, Python i FFmpeg jak wyżej, z klona także Node.js. W menu WampServera, w modułach Apache,
włącz `proxy_module`, `proxy_http_module` i `headers_module`, a `deflate_module` i `filter_module`, żeby
strona szła skompresowana.

Bez FFmpeg serwer działa, ale nie ma miniatur, czasu trwania filmów, napisów z pliku ani trybu
zgodnego. Gdy nie ma go w `PATH`, w kroku 3 dopisz `--ffmpeg-path C:\...\ffmpeg.exe`.

### 2. Baza i jej konto

W phpMyAdmin (`http://localhost/phpmyadmin`), na zakładce SQL, z własnym hasłem w obu liniach:

```sql
CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'media_server'@'localhost' IDENTIFIED BY 'silne-osobne-haslo';
CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY 'silne-osobne-haslo';
GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
```

Ukośnik jest potrzebny tylko w `GRANT`: samo `_` znaczy tam dowolny znak, więc konto otwierałoby też
bazę `media-server`.

### 3. Środowisko i konfiguracja

```powershell
python scripts\install.py --music-root D:\Muzyka --movies-root D:\Filmy
```

Skrypt zapyta o hasło z kroku 2, utworzy `.venv` i prywatny `config\config.local.toml`. Z klona dodaj
`--build-frontend`. Kto nie chce pytać Filmwebu o gatunki filmów, dodaje `--no-title-lookup`. Pliku, który
już jest, skrypt nie nadpisuje.

### 4. Tabele

```powershell
.venv\Scripts\media-server.exe migrate --as-user root
```

Zakłada je konto administratora bazy, bo konto programu nie może zmieniać tabel. W świeżym WampServerze
`root` nie ma hasła: naciśnij Enter.

### 5. Pierwsze konto

```powershell
.venv\Scripts\media-server.exe account-create --username twoja-nazwa --php C:\wamp64\bin\php\php8.x.y\php.exe
```

Bez tego nikt się nie zaloguje, bo rejestracja jest na początku wyłączona.

### 6. Plik dla Apache

```powershell
$text = [IO.File]::ReadAllText("$PWD\deploy\apache\media-next-stage-wamp.conf.example")
$text = $text -replace '(?m)^Define TRYHACKX_MEDIA_ROOT .*$', "Define TRYHACKX_MEDIA_ROOT `"$("$PWD".Replace('\', '/'))`""
$text = $text -replace 'Require all granted', 'Require local'
[IO.File]::WriteAllText('C:\wamp64\alias\media-server.conf', $text)
```

Trzecia linia zostawia serwer tylko dla tego komputera. Dla innych sposobów dostępu zobacz
`PUBLIC-EXPOSURE.md`.

### 7. Strona główna

W `C:\wamp64\bin\apache\apache2.4.x\conf\extra\httpd-vhosts.conf`, w hoście z `ServerName localhost`,
zmień jedną linię, z ukośnikami `/`:

```apache
DocumentRoot "C:/TryHackX/MediaServer/public/assets/build"
```

Potem sprawdź i przeładuj Apache:

```powershell
C:\wamp64\bin\apache\apache2.4.x\bin\httpd.exe -t
Restart-Service wampapache64
```

### 8. Usługa i zadania

```powershell
.venv\Scripts\media-server.exe roots sync --kind music=music --kind movies=movies
powershell -ExecutionPolicy Bypass -File scripts\register-stage-task-windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\register-maintenance-task-windows.ps1 -PhpPath C:\wamp64\bin\php\php8.x.y\php.exe
powershell -ExecutionPolicy Bypass -File scripts\start-stage-windows.ps1
Start-ScheduledTask -TaskName 'TryHackX Media Maintenance'
```

Pierwsze polecenie mówi, co jest w którym folderze (`music`, `movies` albo `mixed`); bez tego nocne
zadanie pomija folder. Ostatnie zaczyna indeksowanie od razu.

### 9. Sprawdzenie

`http://localhost/` pokazuje logowanie, a konto z kroku 5 działa. Usługę sprawdza:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/health/ready
.venv\Scripts\media-server.exe check --database
```

## Po instalacji

Polecenia `media-server …` uruchamia się w folderze programu: `.venv\Scripts\media-server.exe …`.

### Usługa

```powershell
scripts\start-stage-windows.bat
scripts\stop-stage-windows.bat
```

Skrypty rozpoznają usługę po folderze, więc nie zatrzymają cudzego programu ani drugiej instalacji.
Nadzorca z Harmonogramu wznawia usługę po awarii w ciągu kilku sekund, a po pięciu szybkich awariach
przestaje próbować i zostawia powód w `logs\supervisor.log`. Dziennik samej usługi to
`logs\media-server.jsonl`.

Zadania usuwają `scripts\unregister-stage-task-windows.ps1`
i `scripts\unregister-maintenance-task-windows.ps1`.

### Nocny przebieg

Codziennie o 4:15, a gdy komputer był wyłączony, zaraz po starcie: skan folderów, opisy nowych plików
(najwyżej dwie godziny), gatunki filmów i raz w tygodniu przegląd nowości pocztą. Wynik jest
w `logs\maintenance.log`. Skan, opisy i gatunki mają w bazie własne blokady, więc drugi przebieg w tym
samym czasie tylko odmówi. Od ręki:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-maintenance-windows.ps1
```

Raz w tygodniu przebieg czyści też pamięć podręczną po plikach, których już nie ma. Pierwszy raz tylko
liczy. Ręcznie: `media-server cache-prune` pokazuje, co jest zbędne, a `cache-prune --apply` to usuwa.

### Dostęp z internetu

Sposób dostępu najłatwiej zmienić kreatorem. Kto robi to sam, znajdzie wszystko
w `PUBLIC-EXPOSURE.md`. Na Windows dochodzą cztery rzeczy:

- **zapora** wpuszcza domyślnie tylko sieć prywatną, więc potrzebuje reguł dla portów 80 i 443;
- **router** ma je przekierować na ten komputer, a zmienny adres łącza wymaga dynamicznego DNS;
- **certyfikat**: najprościej `win-acme`. Wybierz w nim zapis „PEM files”, jako folder strony podaj
  `public\assets\build`, a jako skrypt po odnowieniu `Restart-Service wampapache64`, bo Apache czyta
  certyfikat tylko przy starcie. Port 80 też musi być otwarty, inaczej odnowienie nie dojdzie;
- **wersje**: `ServerTokens Prod` i `ServerSignature Off` w `httpd.conf` oraz `expose_php = Off`
  w `php.ini` Apache'a.

Ochrona przed botami działa jak na Debianie (`INSTALL-DEBIAN.md`), poza `fail2ban`, którego Windows nie
ma: zostają blokady samego serwera, z listą w panelu. Limity powolnych żądań są
w `deploy/apache/media-hardening-vhost.conf.example` (wymaga `reqtimeout_module`).

### Długie nazwy plików

Windows domyślnie nie otwiera ścieżek dłuższych niż 260 znaków, więc części albumów nie widać albo nie
grają. Kreator proponuje to zmienić na podsumowaniu, a `media-server check` podaje gotowe polecenie.
Potem uruchom serwer ponownie.

### Konta i klucze

Zapomniane hasło ustawia `account-password` zamiast `account-create` z kroku 5. Konto jest wtedy
wylogowane wszędzie, a wysłane do niego linki przestają działać.

**Zanim zmienisz `transfer_key`** w konfiguracji, zresetuj w panelu weryfikację dwuetapową kont, które
jej używają: ich kody są zaszyfrowane starym kluczem. Gdy klucz jest już nowy i nie masz jak wejść,
`account-create` z inną nazwą założy konto ratunkowe.

### Aktualizacja bez kreatora

Zrób kopię bazy (`BACKUP.md`), zatrzymaj usługę, podmień pliki programu, a potem powtórz kroki 3, 4 i 6
i uruchom usługę. Migrację przerwaną w połowie uruchom jeszcze raz: zacznie od miejsca, w którym
stanęła.

### Przeniesienie do innego folderu

1. Zrób kopię folderu i bazy.
2. Zatrzymaj usługę i jako administrator uruchom `scripts\unregister-stage-task-windows.ps1`.
3. Przenieś wszystko poza środowiskiem Pythona:
   `robocopy STARY NOWY /E /MOVE /XD STARY\.venv STARY\frontend\node_modules`.
4. W nowym folderze uruchom `Zainstaluj.cmd` i wybierz „Napraw”.
5. W instalacji zrobionej poleceniami popraw jeszcze folder w pliku `alias\` i w `httpd-vhosts.conf`.

### Kopia zapasowa

Co zapisać i jak to przywrócić, opisuje `BACKUP.md`.
