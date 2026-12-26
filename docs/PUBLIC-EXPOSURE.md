# Skąd serwer ma być dostępny

Są cztery sposoby. Każdy ustawia instalator: na Windows kreator, strona „Dostęp”, na Debianie
`zainstaluj-debian.sh`. Tutaj jest to, co instalator wtedy ustawia, dlaczego, i jak zrobić to ręcznie.

| Sposób | Kto kończy HTTPS | Co widzi gość |
|---|---|---|
| **Tylko ten komputer** | nikt, wystarcza HTTP | nic: dostęp tylko z tej maszyny |
| **Sieć domowa** | nikt | adres z domu, na przykład `192.168.1.10` |
| **Własna domena** | ten Apache | adres tego serwera |
| **Przez VPS** | VPS, a do domu idzie drugie szyfrowane połączenie | adres VPS; domowy zostaje ukryty |

## Zasady wspólne

**Strona stoi pod głównym adresem.** Decyduje o tym `DocumentRoot` hosta, ustawiony na
`public/assets/build`. Dwa pliki z `deploy/apache` (`media-next.conf.example`
i `media-transfer.conf.example`) dają adresy, nagłówki i trasę plików, ale nie nazwę ani `DocumentRoot`,
więc bez hosta pod adresem stoi domyślna strona Apache'a, a `configtest` i tak mówi „Syntax OK”. Gotowy
host jest w `deploy/apache/media-vhost.conf.example`.

**Wszystko, co wychodzi poza dom, potrzebuje trzech rzeczy:**

1. **HTTPS.** Serwer odrzuca logowanie po zwykłym HTTP, żeby hasło nie szło tekstem. Na porcie 80 ma być
   przekierowanie, a nie sama strona, bo wtedy ładuje się poprawnie i odbija każde kliknięcie.
2. **HSTS**: `Header always set Strict-Transport-Security "max-age=31536000"`. Po pierwszej wizycie
   przeglądarka nie spróbuje już HTTP.
3. **Pełny adres w konfiguracji.** Inaczej linki w listach e-mail nie działają:

   ```toml
   [app]
   base_url = "https://twoj.host/"
   ```

Ustawienia, które się nie zgadzają, wypisuje `media-server check`, a na działającym serwerze czerwony pasek
w panelu.

**Reguły dostępu w Apache.** W obu plikach z `deploy/apache` jest wybór: `Require local` (tylko ten komputer)
albo `Require all granted` (sieć). Oba muszą być takie same: gdy strona jest otwarta, a trasa plików nie,
biblioteka się wyświetla, ale nic nie gra. Otwarcie trasy plików jest zamierzone. Każdy plik chroni
podpisany bilet, ważny krótko i wydawany zalogowanym, a stan usługi i zlecenia zadań zostają zamknięte
osobną regułą.

**Usługi nie wystawia się wprost.** Nasłuchuje tylko na `127.0.0.1`. Bez Apache nie ma HTTPS, a jej trasy
stanu i zleceń byłyby otwarte dla każdego.

**W podkatalogu** (`/media-next/` zamiast `/`) serwer też może stać. Ta sama ścieżka musi wtedy być w trzech
miejscach: przy budowaniu strony (`MEDIA_APP_BASE=/media-next/ npm run build`, w Git Bashu z
`MSYS_NO_PATHCONV=1`), w Apache (`Alias "/media-next/" "…/public/assets/build/"` zamiast `DocumentRoot`
i ten sam przedrostek w `AliasMatch` profilu) oraz w `[app] base_url`.

## Tylko ten komputer

`Require local` w Apache, a w konfiguracji ani `[app] base_url`, ani `[proxy]`. HTTP z tego komputera jest
dozwolone zawsze.

## Sieć domowa

`Require local` i `Require ip 192.168.0.0/16` (albo Twój zakres) w Apache, a w konfiguracji zgoda na HTTP:

```toml
[session]
require_https = false
```

**To zdjęcie zabezpieczenia.** Hasło i ciasteczko idą tekstem po całej sieci, także przez Wi-Fi dla gości.
Wyłączenie dotyczy wszystkich, więc nie łącz go z dostępem z internetu. Aplikacji nie da się wtedy
zainstalować na telefonie, bo przeglądarki wymagają do tego HTTPS.

Lepiej, choć dłużej: własna nazwa w domowym DNS i certyfikat z Let's Encrypt przez wyzwanie DNS-01. Wtedy
`require_https` zostaje włączone.

## Własna domena

Domena wskazuje na ten serwer, a Apache ma certyfikat, przekierowanie z portu 80 i HSTS, jak
w `media-vhost.conf.example`. `[proxy] trusted` zostaje puste: nagłówki `X-Forwarded-*` są wtedy
ignorowane i nikt nie poda się za inny adres.

Na komputerze w domu dochodzi przekierowanie portów 80 i 443 na routerze oraz dynamiczny DNS, bo adres
łącza zwykle się zmienia. Port 80 jest potrzebny do odnawiania certyfikatu.

## Przez VPS

Serwer stoi w domu, a świat widzi tylko VPS. Działa też wtedy, gdy dostawca łącza blokuje port 80. Dom
ustawia instalator, a dla VPS daje folder z plikami, instrukcją i skryptem `vps-setup.sh`, który robi tam
wszystko. Poniżej to samo z przykładowymi wartościami: domena `media.example.org`, VPS `203.0.113.10`,
łącze domowe `198.51.100.7`, komputer w domu `192.168.1.20`.

```text
gość ──HTTPS──▶ VPS 203.0.113.10 (Let's Encrypt) ──HTTPS, przypięty certyfikat──▶ dom 198.51.100.7:443 ──router──▶ 192.168.1.20:443
```

**DNS:** `A media.example.org → 203.0.113.10`, czyli VPS, nie dom. **Router:** TCP 443 →
`192.168.1.20:443`.

**Konfiguracja w domu:**

```toml
[app]
base_url = "https://media.example.org/"

[proxy]
trusted = "203.0.113.10"
```

`trusted` mówi, komu wierzyć na słowo w sprawie adresu gościa. Bez tego wszyscy są dla serwera jedną osobą:
złe hasła obcych zamykają logowanie wszystkim, a ochrona przed zgadywaniem nie działa.

### Dom

Host tylko dla VPS, bez nazwy, która zdradziłaby, czyj to serwer:

```apache
Listen 443
<VirtualHost *:443>
    ServerName origin.invalid
    DocumentRoot "${TRYHACKX_MEDIA_ROOT}/public/assets/build"

    SSLEngine on
    SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1
    SSLCertificateFile "C:/TryHackX/MediaServer/config/origin/origin-cert.pem"
    SSLCertificateKeyFile "C:/TryHackX/MediaServer/config/origin/origin-key.pem"
</VirtualHost>
```

We wszystkich regułach dostępu `Require local` i `Require ip 203.0.113.10`.

**Własny certyfikat zamiast `SSLProxyVerify none`.** Bez sprawdzania certyfikatu połączenie VPS z domem jest
szyfrowane, ale kto wepnie się po drodze, czyta hasła wszystkich. Dom ma więc certyfikat na dziesięć lat,
podpisany samodzielnie, a VPS ufa tylko jemu. Instalator robi go sam. Ręcznie, w WampServerze:

```powershell
$apache = 'C:\wamp64\bin\apache\apache2.4.x'
& "$apache\bin\openssl.exe" req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 3650 `
    -config "$apache\conf\openssl.cnf" -subj "/CN=origin" -addext "basicConstraints=critical,CA:FALSE" `
    -addext "extendedKeyUsage=serverAuth" -addext "authorityKeyIdentifier=keyid:always" `
    -keyout origin-key.pem -out origin-cert.pem
```

To te same pola co w instalatorach. `CA:FALSE`, bo certyfikatu urzędu pokazanego przez serwer Firefox nie
przepuszcza wcale. Bez `keyUsage`, bo starszy OpenSSL na VPS-ie nie uznałby go za zaufany. Na VPS trafia tylko
`origin-cert.pem`, nigdy klucz.

**Port 443 tylko dla VPS.** Skanery internetu odwiedzają każdy adres co kilka dni i zapisują certyfikaty. Dlatego
zapora wpuszcza wyłącznie VPS, a certyfikat nie zawiera domeny. Na Windows ogólne reguły „Apache HTTP Server”
trzeba przy tym wyłączyć, bo reguły zezwalające się sumują. Z innej sieci `curl -vk https://198.51.100.7/` ma się
skończyć przekroczeniem czasu.

### VPS

Debian, `a2enmod proxy proxy_http ssl headers setenvif`. Najpierw port 80 i certyfikat:

```apache
<VirtualHost *:80>
    ServerName media.example.org
    Alias /.well-known/acme-challenge/ /var/www/tryhackx-media/.well-known/acme-challenge/
    <Directory /var/www/tryhackx-media/.well-known/acme-challenge/>
        Options None
        AllowOverride None
        Require all granted
    </Directory>
    RedirectMatch permanent "^/(?!\.well-known/acme-challenge/)(.*)$" "https://media.example.org/$1"
</VirtualHost>
```

```bash
certbot certonly --webroot -w /var/www/tryhackx-media -d media.example.org --deploy-hook "systemctl reload apache2"
```

Potem port 443:

```apache
<VirtualHost *:443>
    ServerName media.example.org

    SSLEngine on
    SSLCertificateFile    /etc/letsencrypt/live/media.example.org/fullchain.pem
    SSLCertificateKeyFile /etc/letsencrypt/live/media.example.org/privkey.pem
    Header always set Strict-Transport-Security "max-age=31536000"

    # Strona na czas, gdy dom nie odpowiada; stoi tutaj, nie w domu.
    Alias /maintenance.html /var/www/tryhackx-media/maintenance.html
    <Directory /var/www/tryhackx-media>
        Options None
        AllowOverride None
        Require all granted
    </Directory>
    ErrorDocument 502 /maintenance.html
    ErrorDocument 503 /maintenance.html
    ErrorDocument 504 /maintenance.html

    # Do domu po HTTPS, sprawdzane względem jednego certyfikatu.
    SSLProxyEngine On
    SSLProxyVerify require
    SSLProxyVerifyDepth 1
    SSLProxyCACertificateFile /etc/apache2/tryhackx-media/origin.crt
    SSLProxyCheckPeerName off
    SSLProxyCheckPeerCN off
    SSLProxyCheckPeerExpire on
    SSLProxyProtocol all -SSLv3 -TLSv1 -TLSv1.1

    # Kim jest gość, mówi VPS; co przysłał sam gość, ginie.
    ProxyRequests Off
    ProxyPreserveHost On
    ProxyAddHeaders Off
    RequestHeader set X-Forwarded-For "expr=%{REMOTE_ADDR}"
    RequestHeader set X-Forwarded-Proto "https"
    RequestHeader unset Forwarded
    RequestHeader unset X-Forwarded-Host
    RequestHeader unset X-Real-IP

    ProxyTimeout 60
    ProxyPass /maintenance.html !
    ProxyPass /media-transfer/ https://198.51.100.7/media-transfer/ connectiontimeout=5 timeout=3600 retry=0 nocanon
    ProxyPass / https://198.51.100.7/ connectiontimeout=5 timeout=60 retry=0
    ProxyPassReverse / https://198.51.100.7/
</VirtualHost>
```

Warto wiedzieć:

- Trasa plików ma osobną linię i musi stać **nad** `ProxyPass /`. Film to jedno długie żądanie, stąd godzina,
  a `nocanon` nie zmienia znaków w bilecie.
- Minuta na resztę to zapas na tryb zgodny, który uruchamia FFmpeg, zanim wyśle pierwszy bajt.
- **Bez `ProxyErrorOverride On`.** Podmienia każdą odpowiedź z kodem błędu, także te, które czyta strona.
- Inny proxy niż Apache musi robić to samo: sam ustawiać `X-Forwarded-For` i `X-Forwarded-Proto`, kasować te od
  gościa, przekazywać `Host` i pośredniczyć, a nie przekierowywać.

### Gdy adres domowy się zmienia

Załóż dynamiczny DNS i podaj w liniach `ProxyPass` nazwę zamiast adresu, z parametrem `addressttl=300`: VPS
sprawdza ją wtedy co pięć minut. Starszy Apache go nie zna i trzeba go przeładowywać z zegara. `vps-setup.sh`
robi jedno albo drugie sam. Zapora i `trusted` w domu zależą od adresu VPS, więc ich to nie dotyczy.

### Co mogłoby zdradzić adres domowy

Strona i listy e-mail używają tylko adresu z `base_url`. Zostają rzeczy poza serwerem: rekord DNS wskazujący na
dom, otwarty port z certyfikatem noszącym nazwę strony i inne usługi na tym samym łączu, na przykład poczta
wysyłana wprost.

## Zanim uznasz, że działa

1. `https://twoj.host/` ładuje się i **pozwala się zalogować**.
2. `http://twoj.host/` **przekierowuje** na HTTPS.
3. Utwór **gra**, a plik **się pobiera**.
4. `https://twoj.host/media-transfer/health/ready` oddaje **403**, nie `ready`. Jeśli jest inaczej, sprawdź kolejność
   w pliku trasy: blok, który zamyka stan usługi, musi stać **po** bloku, który ją otwiera, bo późniejsze
   `Require` zastępuje wcześniejsze.
5. Rejestracja nowego konta kończy się listem z **klikalnym** linkiem.
6. Kilka złych haseł z jednego adresu ogranicza tylko ten adres. Gdy wszystkich, popraw `[proxy] trusted`.
7. Na telefonie strona **daje się zainstalować**, a bez sieci pokazuje „Brak połączenia”.
