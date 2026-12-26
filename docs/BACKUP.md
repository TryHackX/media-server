# Kopia zapasowa i odtworzenie

Program pobierzesz jeszcze raz, a bibliotekę serwer zeskanuje od nowa. Nie wróci to, co powstało u Ciebie:

| Co | Jak zrobić kopię |
|---|---|
| ustawienia i klucze serwera oraz baza: konta, oceny, playlisty, miejsca w filmach | jeden zaszyfrowany plik, opisany niżej |
| własne paczki presetów, tekstur i ikon | skopiuj folder `frontend/vendor` |
| filmy i muzyka | własna kopia dysków |

**Kiedy:** po każdej zmianie ustawień (foldery, dostęp, poczta, certyfikat) i regularnie dla bazy, na przykład raz w tygodniu. Po awarii tracisz tyle dni ocen i kont, ile dni ma ostatnia kopia.

**Gdzie:** na innym dysku albo komputerze. Kopia na tym samym dysku przepada razem z nim. Wystarczą dwie: najnowsza i poprzednia.

**Hasło do kopii** trzymaj w menedżerze haseł i w jednym miejscu poza komputerem, nigdy obok pliku. Bez hasła kopii nie otworzy nikt, także Ty.

## Zrób kopię

Windows, PowerShell uruchomiony jako administrator, w folderze serwera:

```powershell
.venv\Scripts\python.exe scripts\secret-backup.py encrypt
```

Debian:

```bash
sudo /opt/tryhackx-media-server/current/.venv/bin/python \
    /opt/tryhackx-media-server/current/scripts/secret-backup.py encrypt
```

Skrypt pyta dwa razy o hasło (co najmniej 12 znaków), wypisuje, co wziął, i podaje nazwę pliku `secrets-<data>.thxbak`. Na Windows plik trafia do folderu `backups`, na Debianie do `/var/backups/tryhackx-media-server/`. **Przenieś go stamtąd na inny dysk albo komputer.**

Przydatne dodatki:

- `--include ŚCIEŻKA` dokłada plik albo folder, na przykład certyfikat, który leży gdzie indziej. W kopii taki plik stoi w `external/<folder>/`, a `external/spis.txt` mówi, skąd pochodzi.
- `--no-database` robi kopię samych ustawień i kluczy.
- `--config PLIK` wskazuje ustawienia, które nie leżą w zwykłym miejscu.
- `--mysqldump PLIK` wskazuje program do kopiowania bazy. Zwykle nie trzeba: skrypt sam sprawdza, czy to MySQL, czy MariaDB.
- `database` zamiast `encrypt` zapisuje samą bazę, bez szyfrowania, do pliku `.sql.gz` i zostawia pięć najnowszych.

## Sprawdź kopię

```powershell
.venv\Scripts\python.exe scripts\secret-backup.py list D:\kopie\secrets-20261226-200000.thxbak
```

Na liście muszą być `config/config.local.toml` i `database/dump.sql`, obie z rozmiarem większym od zera. Zrób to po pierwszej kopii i co jakiś czas później. Kopia, której nikt nie otworzył, jest tylko nadzieją.

## Przywrócenie kopii bazy

Potrzebne po nieudanej aktualizacji. Oba instalatory robią kopię bazy, zanim ją zmienią:

- Windows: `backups\database\<baza>-<data>-before-<wersja>.sql` w folderze serwera,
- Debian: `/var/backups/tryhackx-media-server/database/<baza>-<data>.sql.gz`.

Nadaje się też `database/dump.sql` z zaszyfrowanej kopii. Przywrócenie **kasuje obecną bazę**, więc znika wszystko, co przybyło po zrobieniu kopii. Dlatego najpierw sprawdź plik.

### Windows

PowerShell, w folderze serwera. Zacznij od czterech wartości. Nazwa bazy i port są w `config\config.local.toml`, w sekcji `[database]`:

```powershell
$kopia  = "C:\TryHackX\MediaServer\backups\database\media_server-20261226-200000-before-1.0.2.sql"
$klient = "C:\wamp64\bin\mysql\mysql8.4.7\bin\mysql.exe"
$port   = 3306
$baza   = "media_server"
```

Gdy serwer używa MariaDB, `$klient` to jej własny program, na przykład `C:\wamp64\bin\mariadb\mariadb11.4.9\bin\mysql.exe`, a port to zwykle 3307.

1. Sprawdź kopię. Rozmiar musi być większy od zera, a ostatnia linia ma się zaczynać od `-- Dump completed`:

   ```powershell
   Get-Item $kopia | Select-Object Length, LastWriteTime
   Get-Content $kopia -Tail 1
   ```

2. Zatrzymaj usługę:

   ```powershell
   scripts\stop-stage-windows.bat
   ```

3. Wgraj kopię. Każde polecenie pyta o hasło konta `root`. W świeżym WampServerze jest puste, więc wystarczy Enter:

   ```powershell
   & $klient --host=127.0.0.1 --port=$port --user=root --password --execute="DROP DATABASE $baza; CREATE DATABASE $baza CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   cmd /c "`"$klient`" --host=127.0.0.1 --port=$port --user=root --password --default-character-set=utf8mb4 $baza < `"$kopia`""
   ```

4. Baza jest teraz taka jak przed aktualizacją. Uruchom aktualizację jeszcze raz albo wgraj poprzednią wersję programu i włącz usługę poleceniem `scripts\start-stage-windows.bat`.

### Debian

```bash
kopia=/var/backups/tryhackx-media-server/database/media_server-20261226-200000.sql.gz
baza=media_server
sudo gzip -t "$kopia" && sudo zcat "$kopia" | tail -n 1     # ma się zaczynać od: -- Dump completed
```

Dopiero gdy ta linia się zgadza:

```bash
sudo systemctl stop tryhackx-media-transfer
sudo mariadb -e "DROP DATABASE $baza; CREATE DATABASE $baza CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
sudo zcat "$kopia" | sudo mariadb "$baza"
```

Potem wróć do poprzedniej wersji programu (to także włącza usługę):

```bash
sudo bash /opt/tryhackx-media-server/current/scripts/release-debian.sh --rollback
```

albo dokończ aktualizację: `sudo bash zainstaluj-debian.sh --zmien migracje`, a po niej `sudo systemctl start tryhackx-media-transfer`.

## Odtworzenie całego serwera

Nowy komputer albo nowy dysk. Potrzebujesz pliku `.thxbak`, hasła do niego i paczki programu w tej samej albo nowszej wersji.

Ustawienia odtwarzaj zawsze razem z bazą. Kluczem z ustawień zaszyfrowane są kody z telefonu, więc sama baza z nowym kluczem nie wpuści nikogo, kto ich używa.

### Windows

1. Zainstaluj WampServer, Pythona i FFmpeg, jak przy pierwszej instalacji (`INSTALL-WINDOWS.md`).
2. Rozpakuj paczkę programu do docelowego folderu, na przykład `C:\TryHackX\MediaServer`. Kreatora jeszcze nie uruchamiaj. Kto używa własnych paczek z `frontend\vendor`, zamiast paczki programu klonuje repozytorium, wkłada je i buduje stronę: `npm --prefix frontend ci`, potem `npm --prefix frontend run build`.
3. Przygotuj Pythona w tym folderze:

   ```powershell
   cd C:\TryHackX\MediaServer
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install --disable-pip-version-check --require-hashes -r requirements.lock
   .venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
   ```

4. Otwórz kopię w folderze zamkniętym dla innych kont, bo będą w nim hasła i klucze (PowerShell jako administrator):

   ```powershell
   New-Item -ItemType Directory C:\odtworzone | Out-Null
   icacls C:\odtworzone /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
   .venv\Scripts\python.exe scripts\secret-backup.py decrypt D:\kopie\secrets-20261226-200000.thxbak --output-dir C:\odtworzone
   Copy-Item C:\odtworzone\config\* config\ -Recurse
   ```

   `integrations\php\stage\config.local.php` i pliki z `external\` wracają na swoje miejsca, jeśli były w kopii (`external\spis.txt` podaje dawne ścieżki). Własny certyfikat domu musi wrócić, bo VPS ufa tylko jemu.

5. Załóż bazę i jej konto. Nazwę, konto i hasło weź z `config\config.local.toml`, z sekcji `[database]`. W kliencie bazy, jako `root`:

   ```sql
   CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'media_server'@'localhost' IDENTIFIED BY '<hasło z config.local.toml>';
   CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY '<to samo hasło>';
   GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
   ```

   Wgraj do niej `C:\odtworzone\database\dump.sql` drugim poleceniem z kroku 3 w „Przywrócenie kopii bazy”, a potem dociągnij ją do wersji programu:

   ```powershell
   .venv\Scripts\python.exe -m media_server --config config\config.local.toml migrate --as-user root
   ```

6. Uruchom `Zainstaluj.cmd` z tego folderu i wybierz **Napraw**. Kreator odtworzy prawa plików, plik Apache, reguły zapory i oba zadania, a potem uruchomi usługę. Gdy w kopii nie było `installer.local.json`, plik Apache odtwarza „Sposób dostępu”.
7. Jeśli filmy i muzyka leżą teraz gdzie indziej, wybierz „Foldery z mediami” i „Zmień ścieżkę…”. Oceny i playlisty zostają przy plikach.
8. Usuń `C:\odtworzone`.

### Debian

1. Zainstaluj serwer od nowa tą samą albo nowszą paczką (`INSTALL-DEBIAN.md`), z tą samą nazwą bazy i konta co dawniej.
2. Otwórz kopię:

   ```bash
   sudo /opt/tryhackx-media-server/current/.venv/bin/python \
       /opt/tryhackx-media-server/current/scripts/secret-backup.py decrypt ~/secrets-20261226-200000.thxbak \
       --output-dir /root/odtworzone
   ```

3. Zatrzymaj usługę i przywróć dawne ustawienia i klucze:

   ```bash
   sudo systemctl stop tryhackx-media-transfer
   sudo install -m 0640 -o root -g www-data /root/odtworzone/config/config.local.toml /etc/tryhackx-media-server/config.local.toml
   sudo sh -c 'test ! -d /root/odtworzone/config/origin || cp /root/odtworzone/config/origin/* /etc/tryhackx-media-server/origin/'
   ```

   Pliku `config.migrate.toml` nie kopiuj: nowa instalacja ma własny, z własnym hasłem.

4. Konto bazy musi mieć hasło z przywróconego pliku (sekcja `[database]`):

   ```bash
   sudo mariadb -e "ALTER USER 'media_server'@'localhost' IDENTIFIED BY '<hasło>'; ALTER USER 'media_server'@'127.0.0.1' IDENTIFIED BY '<hasło>';"
   ```

5. Wgraj bazę:

   ```bash
   sudo mariadb -e "DROP DATABASE media_server; CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   sudo sh -c 'mariadb media_server < /root/odtworzone/database/dump.sql'
   sudo bash zainstaluj-debian.sh --zmien migracje
   sudo systemctl start tryhackx-media-transfer
   ```

6. Jeśli zmieniły się foldery albo adres: `sudo bash zainstaluj-debian.sh --zmien foldery` i `--zmien dostep`.
7. Usuń otwartą kopię: `sudo rm -r /root/odtworzone`.

## Co jest w pliku kopii

Pierwsza linia opisuje szyfrowanie (scrypt i AES-256-GCM), dalej jest spakowany zbiór plików. Bez hasła nie widać nawet ich nazw, a zmieniony plik nie da się otworzyć. Baza idzie prosto do szyfrowania i nie leży po drodze na dysku. Hasło bazy nie pojawia się w wierszu poleceń.
