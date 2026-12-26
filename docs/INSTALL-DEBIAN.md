# Instalacja na Debianie 13

Python, Apache i systemd, bez Dockera. Każda wersja programu leży w osobnym katalogu, a dowiązanie
`current` przełącza się na nową dopiero wtedy, gdy ta odpowiada. Zwykle wystarczy **instalator**;
dalej są te same kroki jako polecenia.

## Instalacja instalatorem

### Zanim zaczniesz

1. **Debian 13** z systemd, internetem i dostępem do roota (`sudo`, a gdy go nie ma: `su -`).
   Na innym wydaniu instalator ostrzega i pyta, czy iść dalej.
2. **Program**, jedną z dwóch dróg:
   - **Paczka wydania** `TryHackX-Media-Server-<wersja>-debian.tar.gz` ze strony *Releases*. Strona
     jest już zbudowana.
   - **Klon z GitHuba.** Instalator zbuduje stronę sam, przy każdej instalacji i aktualizacji, i zapyta
     o Node.js z pakietów Debiana. Potrzeba około 2 GB wolnej pamięci. Własne paczki (presety,
     tekstury, Font Awesome Pro) połóż wcześniej w `frontend/vendor`, jak opisuje `FRONTEND.md`.
3. **Foldery z mediami poza `/home` i `/root`**, na przykład w `/srv/media`, czytelne dla konta
   `www-data`. Usługa katalogów domowych nie widzi, a dowiązanie nic nie daje; działa dopiero
   montowanie (`mount --bind`).
4. Dla **własnej domeny**: rekord DNS wskazujący na ten serwer i otwarte porty 80 i 443. Dla dostępu
   **przez VPS**: domena, wynajęty VPS z Debianem albo Ubuntu i przekierowanie portu 443 na domowym
   routerze.

### Uruchomienie

Z paczki:

```bash
tar xzf TryHackX-Media-Server-X.Y.Z-debian.tar.gz
cd TryHackX-Media-Server-X.Y.Z
sudo bash zainstaluj-debian.sh
```

Z klona:

```bash
sudo apt install git
git clone https://github.com/TryHackX/media-server.git
cd media-server
sudo bash zainstaluj-debian.sh
```

| Polecenie | Co robi |
|---|---|
| `sudo bash zainstaluj-debian.sh` | instalacja z pytaniami, a gdy serwer już jest: menu zmian |
| `sudo bash zainstaluj-debian.sh --dry-run` | próba: cała droga, ale polecenia i pliki są tylko wypisane |
| `sudo bash zainstaluj-debian.sh --zmien [co]` | `foldery`, `dostep`, `admin`, `aktualizacja`, `migracje` albo `vps` |
| `sudo bash zainstaluj-debian.sh --odnow` | nowy certyfikat domu bez przerwy (dostęp przez VPS) |
| `sudo bash zainstaluj-debian.sh --odinstaluj` | usuwa to, co instalator założył |
| `sudo bash zainstaluj-debian.sh --status` | co jest zainstalowane |
| `sudo bash zainstaluj-debian.sh --answers plik.toml` | bez pytań, odpowiedzi z pliku |

`--lang en` to samo po angielsku, `--plain` pyta w konsoli zamiast w okienkach, `--help` pokazuje
wszystkie opcje.

### Cztery sposoby dostępu

| Sposób | Co ustawia Apache | Zapora | Certyfikat |
|---|---|---|---|
| **Tylko ten komputer** (C) | port 80, tylko dla siebie | bez zmian | nie ma |
| **Sieć domowa** (D) | port 80, adresy prywatne | port 80 dla sieci domowej | nie ma, więc hasło idzie bez szyfrowania |
| **Własna domena** (S) | port 443, a 80 tylko przekierowuje | SSH, 80 i 443 | Let's Encrypt, własny plik albo tymczasowy |
| **Przez VPS** (P) | port 443, tylko dla VPS | 443 tylko z adresu VPS | własny certyfikat domu, przypięty na VPS |

Co który sposób oznacza dla bezpieczeństwa, opisuje `PUBLIC-EXPOSURE.md`.

### O co pyta i co zmienia

Pyta o sposób dostępu, foldery z mediami, Filmweb, konto administratora i zaporę. Zanim cokolwiek zrobi,
pokazuje pełną listę zmian i czeka na „tak”. Potem:

1. doinstalowuje brakujące pakiety i włącza moduły Apache. Apache, który oddaje PHP do PHP-FPM, zostaje
   przy tym;
2. zakłada bazę z dwoma kontami: jedno tylko czyta i zapisuje dane, drugie (`…_ddl`) zmienia tabele;
3. zapisuje prywatną konfigurację w `/etc/tryhackx-media-server`;
4. buduje wydanie w `/opt/tryhackx-media-server` i uruchamia usługę oraz nocne zadania systemd;
5. zakłada konto administratora, certyfikat, reguły zapory i strony Apache. Gdy `configtest` je
   odrzuci, wszystkie pliki wracają;
6. dodaje polecenie `sudo media-server …` i sprawdza, czy strona odpowiada.

Pierwsze indeksowanie rusza w tle; postęp: `journalctl -u tryhackx-media-maintenance -f`.

Każdy plik systemowy od instalatora zaczyna się linią `# TRYHACKX-MEDIA-SERVER-MANAGED v1`. Pliku bez niej
instalator nie rusza, a kopie podmienionych leżą w `/var/backups/tryhackx-media-server/`.

### Zapora

- **Zapory, która już działa, instalator nie przebudowuje.** Do włączonego `ufw` dopisuje tylko reguły
  serwera. Innej (`firewalld`, własne nftables) nie dotyka wcale i wypisuje porty do otwarcia.
- **Gdy sam włącza `ufw`,** zostawia dostęp do komputera: SSH na każdym jego porcie, a w domu całą sieć
  domową. Inne usługi tego komputera wymienia w planie, bo mogą przestać być osiągalne; ich porty
  dopisuje się w `[firewall] extra_ports` pliku odpowiedzi.
- **SSH spoza domu** przy dostępie z sieci domowej i przez VPS zostaje otwarte tylko dla adresu, z którego
  uruchomiono instalator.
- **Kontenery Dockera** omijają `ufw`; plan o tym ostrzega.
- Reguły serwera mają komentarz `tryhackx-media`, a reguły dostępu do komputera `tryhackx-media-reach`.
  Odinstalowanie usuwa pierwsze, a drugie tylko razem z zaporą.

### Dostęp przez VPS

Dom instalator ustawia sam, a dla VPS zostawia `/etc/tryhackx-media-server/vps-bundle/`: skrypt
`vps-setup.sh`, który robi wszystko, instrukcję krok po kroku z prawdziwymi wartościami i te same pliki
osobno.

Instalator proponuje uruchomić skrypt przez SSH: pokazuje odcisk klucza VPS-a do potwierdzenia i ufa
potem tylko temu kluczowi, a o hasło pyta sam program `ssh`. Można też zrobić to samemu:

```bash
sudo scp /etc/tryhackx-media-server/vps-bundle/vps-setup.sh root@203.0.113.10:
ssh -t root@203.0.113.10 'bash vps-setup.sh'
```

Skrypt można uruchamiać wielokrotnie. Gdy coś się nie uda, przywraca poprzednie pliki. Kod wyjścia 3
znaczy: VPS gotowy, dom jeszcze nie odpowiada (router albo adres). `--usun` zdejmuje konfigurację.

Zostają dwie rzeczy do zrobienia samemu: rekord DNS domeny na adres **VPS** i przekierowanie portu
443 na routerze do tego komputera. Gdy VPS zostanie postawiony od nowa, usuń jego stary klucz:
`sudo ssh-keygen -R <adres> -f /etc/tryhackx-media-server/vps_known_hosts`.

**`--odnow`** wymienia certyfikat domu bez przerwy: VPS przez chwilę ufa staremu i nowemu, a gdy dom
z nowym nie odpowiada, wraca stary.

### Zmiana ustawień, aktualizacja, odinstalowanie

- **`foldery`**: dodanie, usunięcie, zmiana rodzaju. Folder zdjęty z listy znika ze strony, a dodany
  ponownie wraca z ocenami i historią. Odłączony dysk niczego nie zatrzymuje. Z panelu w przeglądarce
  folderów nie da się zmienić, żeby przejęte konto administratora nie wystawiło całego dysku.
- **`dostep`**: konfiguracja, zapora i Apache zmieniają się razem, a gdy coś odmówi, wszystkie wracają,
  także po zerwanym połączeniu SSH.
- **`admin`**: kolejny administrator. Zapomniane hasło: `sudo media-server account-password --username NAZWA`.
- **`aktualizacja`**: z nowej paczki albo z klona po `git pull`. Najpierw kopia bazy do
  `/var/backups/tryhackx-media-server/database/` (po udanej aktualizacji zostaje pięć najnowszych), potem
  nowe wydanie, które samo wraca do poprzedniego, gdy nie odpowiada. Plik poprawiony ręcznie zostaje,
  a nowa wersja leży obok z końcówką `.new`.
- **`migracje`**: kopia bazy i same zmiany tabel. **`vps`**: paczka dla VPS od nowa.
- **`--odinstaluj`**: usługi, strony Apache, reguły zapory i program. O pamięć podręczną, konfigurację,
  kopie bazy i samą bazę pyta osobno, a podsumowanie mówi, co zostaje. Filmów i muzyki oraz pakietów
  Debiana nie usuwa nigdy.

### Bez pytań: plik odpowiedzi

Przykłady są w `installer/debian/examples/`. Hasła w pliku się nie podaje: administratora bierze
`admin.password_file` (plik z `chmod 600`) albo zmienna `TRYHACKX_ADMIN_PASSWORD`, przekazana przez
`sudo --preserve-env=TRYHACKX_ADMIN_PASSWORD`. Nieznany klucz jest błędem, a wszystkie błędy widać naraz.
Przy zmianie plik zmienia tylko to, co w nim jest. Ustawienie VPS-a przez SSH bez pytań potrzebuje
klucza (`vps.ssh_identity_file`) i odcisku (`vps.ssh_host_fingerprint`).

### Gdy coś pójdzie nie tak

- **Dziennik** każdego uruchomienia: `/var/log/tryhackx-media-setup-<data>.log`, bez haseł.
- **Przerwana instalacja:** uruchom instalator jeszcze raz, a dokończy ją z tymi samymi folderami i bazą.
- **„Usługa nie odpowiada na porcie 8765”:** prawie zawsze folder, którego `www-data` nie może czytać.
  `curl http://127.0.0.1:8765/health/ready` powie, który.
- **Let's Encrypt odmówił:** DNS nie wskazuje jeszcze na ten serwer albo port 80 nie dochodzi. Na razie
  można przyjąć certyfikat tymczasowy, a potem `--zmien dostep`.
- **„Apache odrzucił nową konfigurację”:** pliki już wróciły; komunikat cytuje `apache2ctl configtest`.

## Instalacja ręczna

Te same kroki jako polecenia, dla serwera z własną domeną. Inne sposoby dostępu różnią się tylko krokiem 7
i dwoma wpisami w konfiguracji; opisuje je `PUBLIC-EXPOSURE.md`. Program może leżeć gdziekolwiek, poniżej
w `~/src/media-server`: skrypt wydania sam kopiuje go do `/opt`.

### 1. Pakiety

```bash
sudo apt update
sudo apt install python3 python3-venv apache2 libapache2-mod-php \
    php-cli php-mysql php-mbstring php-curl php-xml \
    mariadb-server mariadb-client ffmpeg curl certbot
sudo a2enmod proxy proxy_http headers ssl deflate filter
```

Tylko przy budowaniu strony z klona:

```bash
sudo apt install nodejs npm
```

Bez FFmpeg serwer działa, ale nie ma miniatur, czasu trwania filmów, napisów z pliku ani trybu zgodnego.

### 2. Baza i dwa konta

Wymyśl dwa różne hasła. `sudo mariadb`, a w nim:

```sql
CREATE DATABASE media_server CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'media_server'@'localhost' IDENTIFIED BY 'haslo-programu';
CREATE USER 'media_server'@'127.0.0.1' IDENTIFIED BY 'haslo-programu';
GRANT SELECT, INSERT, UPDATE, DELETE ON `media\_server`.* TO 'media_server'@'localhost', 'media_server'@'127.0.0.1';
CREATE USER 'media_server_ddl'@'localhost' IDENTIFIED BY 'haslo-do-tabel';
CREATE USER 'media_server_ddl'@'127.0.0.1' IDENTIFIED BY 'haslo-do-tabel';
GRANT ALL PRIVILEGES ON `media\_server`.* TO 'media_server_ddl'@'localhost', 'media_server_ddl'@'127.0.0.1';
```

Ukośnik jest potrzebny tylko w `GRANT`: samo `_` znaczy tam dowolny znak, więc konto otwierałoby też bazę
`media-server`.

### 3. Konfiguracja

Najpierw program, z hasłem wpisanym bez echa:

```bash
cd ~/src/media-server
sudo install -d -m 0750 -o root -g www-data /etc/tryhackx-media-server
read -rs -p 'Hasło programu do bazy: ' MEDIA_SERVER_DB_PASSWORD; echo; export MEDIA_SERVER_DB_PASSWORD
sudo --preserve-env=MEDIA_SERVER_DB_PASSWORD python3 scripts/install.py --config-only \
    --config /etc/tryhackx-media-server/config.local.toml \
    --music-root /srv/media/music --movies-root /srv/media/movies \
    --base-url https://twoj.host/
unset MEDIA_SERVER_DB_PASSWORD
```

Potem kopia tej konfiguracji dla konta, które zmienia tabele:

```bash
sudo install -m 0600 /etc/tryhackx-media-server/config.local.toml /etc/tryhackx-media-server/config.migrate.toml
sudo chown root:www-data /etc/tryhackx-media-server/config.local.toml
sudo chmod 0640 /etc/tryhackx-media-server/config.local.toml
sudo nano /etc/tryhackx-media-server/config.migrate.toml
```

W `config.migrate.toml` zmień dwie wartości w `[database]`: `user = "media_server_ddl"` i `password` na hasło
do tabel. Kto nie chce pytać Filmwebu o gatunki filmów, dodaje wyżej `--no-title-lookup`. Bez `--base-url`
linki w listach e-mail nie działają.

### 4. Pierwsze wydanie

```bash
cd ~/src/media-server
sudo bash scripts/release-debian.sh --migrate \
    --migrate-config /etc/tryhackx-media-server/config.migrate.toml \
    --no-service --no-health
```

Z klona dodaj `--build-frontend`. Skrypt kopiuje program, buduje środowisko Pythona ze sprawdzonymi sumami
paczek, zakłada tabele i ustawia `current`.

### 5. Usługa, zadania i polecenie

```bash
sudo cp deploy/systemd/tryhackx-media-* /etc/systemd/system/
sudo install -m 0755 deploy/debian/media-server /usr/local/sbin/media-server
sudo systemctl daemon-reload
sudo systemctl enable --now tryhackx-media-transfer
curl --fail --silent --retry 30 --retry-connrefused --retry-delay 1 http://127.0.0.1:8765/health/ready
```

Odpowiedź `"status":"ready"` znaczy, że usługa działa i widzi foldery.

### 6. Foldery i pierwsze konto

```bash
sudo media-server roots sync --kind music=music --kind movies=movies
sudo media-server account-create --username twoja-nazwa
sudo systemctl enable --now tryhackx-media-maintenance.timer tryhackx-media-digest.timer
sudo systemctl start --no-block tryhackx-media-maintenance
```

Pierwsze polecenie mówi, co jest w którym folderze (`music`, `movies` albo `mixed`); bez tego nocny
przebieg pomija folder. Ostatnie zaczyna indeksowanie w tle. Bez konta nikt się nie zaloguje, bo
rejestracja jest na początku wyłączona.

### 7. Certyfikat i Apache

Certyfikat najpierw, bo Apache ze wskazanym, a nieistniejącym plikiem nie wstanie:

```bash
sudo certbot certonly --webroot -w /var/www/html -d twoj.host --deploy-hook "systemctl reload apache2"
```

Potem trzy pliki:

```bash
cd ~/src/media-server
sudo cp deploy/apache/media-next.conf.example /etc/apache2/conf-available/media-next.conf
sudo cp deploy/apache/media-transfer.conf.example /etc/apache2/conf-available/media-transfer.conf
sudo cp deploy/apache/media-vhost.conf.example /etc/apache2/sites-available/tryhackx-media.conf
sudo sed -i 's/^    Require local$/    Require all granted/' /etc/apache2/conf-available/media-transfer.conf
sudo nano /etc/apache2/sites-available/tryhackx-media.conf
```

W hoście wpisz nazwę domeny, `/opt/tryhackx-media-server/current`,
`/etc/tryhackx-media-server/config.local.toml` i ścieżki certyfikatu. Linia z `sed` otwiera pliki także dla
gości z sieci; chroni je podpisany bilet, który strona wydaje zalogowanym. Oba pliki z `conf-available`
wciąga host, więc nie włączaj ich przez `a2enconf`. Na koniec:

```bash
sudo a2ensite tryhackx-media
sudo apache2ctl configtest && sudo systemctl reload apache2
sudo certbot renew --dry-run
```

Test uruchamiaj po `a2ensite`: wcześniej Apache tego pliku nie czyta.

### 8. Sprawdzenie

`https://twoj.host/` pokazuje logowanie, a konto z kroku 6 działa. `sudo media-server check --database`
sprawdza ustawienia, a całą listę podaje `PUBLIC-EXPOSURE.md`, „Zanim uznasz, że działa”.

## Po instalacji

### Gdzie co leży

| Ścieżka | Co tam jest |
|---|---|
| `/opt/tryhackx-media-server/current` | działające wydanie; obok `previous` i `releases/` |
| `/etc/tryhackx-media-server/config.local.toml` | prywatna konfiguracja |
| `/var/lib/tryhackx-media-server` | miniatury, napisy, zamienione utwory, statystyki |
| `/var/log/tryhackx-media-server` | dziennik usługi i listy e-mail, dopóki nie ma SMTP |
| `/var/cache/tryhackx-media-server` | paczki wizualizacji do następnego budowania; można skasować |

Kodowanie sprzętowe (`h264_nvenc`) w usłudze nie działa, bo jej jednostka nie widzi urządzeń. Pamięć podręczną
przeniesioną gdzie indziej (`--thumbnail-cache`, `--subtitle-cache`) dopisz do `ReadWritePaths=` w jednostce.

### Nocny przebieg

Codziennie o 4:15: skan folderów, opisy nowych plików (najwyżej dwie godziny), gatunki filmów. Przegląd
nowości pocztą ma własne zadanie. Raz w tygodniu przebieg czyści pamięć podręczną po plikach, których już nie
ma; pierwszy raz tylko liczy. Ręcznie: `sudo media-server cache-prune`, a z `--apply` naprawdę.

### Aktualizacja i powrót bez instalatora

```bash
cd ~/src/media-server && git pull
sudo bash scripts/release-debian.sh --build-frontend --migrate \
    --migrate-config /etc/tryhackx-media-server/config.migrate.toml
```

Nowe wydanie powstaje obok działającego. Skrypt robi kopię bazy, zmienia tabele, przełącza `current` i czeka na
odpowiedź. Gdy jej nie ma, wraca na poprzednie. Na dysku zostają trzy wydania (`--keep`).

```bash
sudo bash scripts/release-debian.sh --list
sudo bash scripts/release-debian.sh --rollback
```

Powrót programu nie cofa zmian w bazie i zwykle nie musi. Kopię bazy przywraca `BACKUP.md`.

### Kopia zapasowa

Kopie bazy robione przy aktualizacji leżą na tym samym dysku. Zaszyfrowaną kopię ustawień, kluczy i bazy,
którą trzeba przenieść gdzie indziej, opisuje `BACKUP.md`.

### Konta i klucze

**Zanim zmienisz `transfer_key`** w konfiguracji, zresetuj w panelu weryfikację dwuetapową kont, które jej
używają: ich kody są zaszyfrowane starym kluczem. Gdy klucz jest już nowy i nie masz jak wejść,
`sudo media-server account-create` z inną nazwą założy konto ratunkowe.

### Dzienniki

```bash
curl --fail http://127.0.0.1:8765/health/status
sudo journalctl -u tryhackx-media-transfer --since today
sudo journalctl -u tryhackx-media-maintenance --since yesterday
sudo tail -n 50 /var/log/tryhackx-media-server/media-server.jsonl
```

### Świadome ograniczenia

- **Usługa i strona dzielą konto `www-data`.** Inna aplikacja PHP na tym samym Apache'u mogłaby przeczytać
  konfigurację z hasłem bazy, więc obcych najlepiej tu nie trzymać.
- **Skrypt wydania działa jako root**, razem z `npm ci` przy budowaniu z klona. Paczka wydania go nie potrzebuje.
- **Jednostki systemd** odcinają usługę od systemu, ale nie mają filtra wywołań ani adresów, bo usługa
  pobiera opisy z sieci i uruchamia FFmpeg.

## Cloudflare, fail2ban i limity połączeń

Serwer broni się sam: liczy złe logowania i nietypowy ruch, prosi o wyzwanie, a na końcu blokuje (panel,
„Bezpieczeństwo”). Trzy rzeczy niżej są dodatkiem i żadna nie jest potrzebna.

### Cloudflare

Warunki darmowych planów nie pozwalają przepuszczać przez proxy filmów i dużych plików, a wszystkie idą z tej
samej domeny co strona. Nazwa strony powinna więc zostać jako **„DNS only”**. Turnstile (wyzwanie przy
logowaniu) działa bez proxy.

Kto mimo to włączy proxy dla strony bez filmów, potrzebuje trybu SSL „Full (strict)”, portów 80 i 443 tylko dla
adresów Cloudflare i modułu `remoteip` (`RemoteIPHeader CF-Connecting-IP`, `RemoteIPTrustedProxyList`), żeby
serwer widział adresy gości.

### fail2ban

Instalator proponuje go przy własnej domenie. Ręcznie:

```bash
sudo apt install fail2ban
sudo cp deploy/fail2ban/filter.d/tryhackx-media-auth.conf.example /etc/fail2ban/filter.d/tryhackx-media-auth.conf
sudo cp deploy/fail2ban/jail.d/tryhackx-media.conf.example /etc/fail2ban/jail.d/tryhackx-media.conf
sudo systemctl reload fail2ban
sudo fail2ban-client status tryhackx-media-auth
```

Strona zapisuje jedną linię na odrzucone logowanie, a adres dopisuje Apache, dlatego `error_log` w `php.ini`
Apache'a ma zostać nieustawiony. Ban zdejmuje `sudo fail2ban-client set tryhackx-media-auth unbanip <adres>`.
Za VPS-em fail2ban w domu nie ma sensu: wszyscy przychodzą z jednego adresu, więc jego miejsce jest na VPS.

### Limity w Apache

- `deploy/apache/media-hardening-vhost.conf.example`: do hosta serwera. Ucina powolne żądania, ale nie długie
  filmy.
- `deploy/apache/media-hardening.conf.example`: dla całego Apache, przez `a2enconf`. Na serwerze z innymi
  stronami najpierw przejrzyj liczby. Ukrywa też wersje Apache; PHP ukrywa `expose_php = Off`.

Limitu połączeń na adres Apache nie ma. Serwer wystawiony wprost może go mieć w nftables:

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

Za VPS-em wszystkie połączenia mają jego adres, więc taki limit zablokowałby wszystkich naraz.
