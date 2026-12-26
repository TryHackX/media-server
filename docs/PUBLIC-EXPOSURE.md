# Where the server can be reached from

There are four ways. The installer sets up each of them: on Windows the wizard, on its “Access” page, on Debian `zainstaluj-debian.sh`. Here is
what the installer sets then, why, and how to do it by hand.

| Way | Who ends HTTPS | What a visitor sees |
|---|---|---|
| **This computer only** | nobody, HTTP is enough | nothing: access from this machine only |
| **Home network** | nobody | an address of the house, such as `192.168.1.10` |
| **Own domain** | this Apache | the address of this server |
| **Through a VPS** | the VPS, and a second encrypted connection goes to the house | the address of the VPS; the home one stays hidden |

## Common rules

**The page stands at the root of the address.** The host's `DocumentRoot` decides that, set to `public/assets/build`. Two files in `deploy/apache`
(`media-next.conf.example` and `media-transfer.conf.example`) give addresses, headers and the route of files, but no name and no `DocumentRoot`. So
without a host the address shows Apache's default page, and `configtest` still says “Syntax OK”. A ready host is in
`deploy/apache/media-vhost.conf.example`.

**Whatever goes beyond the house needs three things:**

1. **HTTPS.** The server refuses signing in over plain HTTP, so that no password goes as text. Port 80 should redirect and not serve the page
   itself, because then it loads correctly and turns down every press.
2. **HSTS**: `Header always set Strict-Transport-Security "max-age=31536000"`. After the first visit a browser does not try HTTP again.
3. **The full address in the configuration.** Without it the links in e-mails do not work:

   ```toml
   [app]
   base_url = "https://your.host/"
   ```

`media-server check` names settings that do not agree, and on a running server a red bar in the panel does.

**Access rules in Apache.** Both files in `deploy/apache` have a choice: `Require local` (this computer only) or `Require all granted` (the
network). Both have to be the same: when the page is open and the route of files is not, the library is shown but nothing plays. The open route of
files is meant to be open. A signed ticket protects every file, valid for a short time and given to those who are signed in, and a separate rule
keeps the service's state and its jobs closed.

**The service is never exposed directly.** It listens on `127.0.0.1` only. Without Apache there is no HTTPS, and its routes for state and jobs would be
open to everybody.

**In a subfolder** (`/media-next/` instead of `/`) the server can stand too. The same path then has to be in three places: when building the page
(`MEDIA_APP_BASE=/media-next/ npm run build`, in Git Bash with `MSYS_NO_PATHCONV=1`), in Apache
(`Alias "/media-next/" "…/public/assets/build/"` instead of `DocumentRoot`, and the same prefix in the `AliasMatch` of profiles), and in
`[app] base_url`.

## This computer only

`Require local` in Apache, and in the configuration neither `[app] base_url` nor `[proxy]`. HTTP from this computer is always allowed.

## Home network

`Require local` and `Require ip 192.168.0.0/16` (or your own range) in Apache, and in the configuration consent to HTTP:

```toml
[session]
require_https = false
```

**This takes a protection off.** Passwords and cookies go as text over the whole network, also over a guest Wi-Fi. It is off for everybody, so never
combine it with access from the internet. The application cannot be installed on a phone then, because browsers require HTTPS for that.

Better, though longer: a name of your own in the home DNS, and a Let's Encrypt certificate through the DNS-01 challenge. Then `require_https` stays
on.

## Own domain

The domain points at this server, and Apache has the certificate, the redirect from port 80 and HSTS, as in `media-vhost.conf.example`.
`[proxy] trusted` stays empty: `X-Forwarded-*` headers are ignored then, and nobody can pass for another address.

For a computer at home add a redirect of ports 80 and 443 on the router, and dynamic DNS, because the address of a home line usually changes. Port 80
is needed to renew the certificate.

## Through a VPS

The server stands at home, and the world sees only the VPS. This also works when the provider blocks port 80. The installer sets up the house, and for
the VPS it gives a folder with files, instructions and the script `vps-setup.sh`, which does everything there. Below is the same with example values:
domain `media.example.org`, VPS `203.0.113.10`, home line `198.51.100.7`, computer at home `192.168.1.20`.

```text
visitor ──HTTPS──▶ VPS 203.0.113.10 (Let's Encrypt) ──HTTPS, pinned certificate──▶ home 198.51.100.7:443 ──router──▶ 192.168.1.20:443
```

**DNS:** `A media.example.org → 203.0.113.10`, the VPS and not the house. **Router:** TCP 443 → `192.168.1.20:443`.

**The configuration at home:**

```toml
[app]
base_url = "https://media.example.org/"

[proxy]
trusted = "203.0.113.10"
```

`trusted` says whose word to take about a visitor's address. Without it everybody is one person to the server: strangers' wrong passwords close the
sign-in for all, and the protection against guessing does not work.

### The house

A host for the VPS only, without a name that would tell whose server it is:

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

In all access rules `Require local` and `Require ip 203.0.113.10`.

**A certificate of your own instead of `SSLProxyVerify none`.** Without a check of the certificate the connection between the VPS and the house is
encrypted, but whoever gets in between reads everybody's passwords. So the house has a certificate for ten years, signed by itself, and the VPS trusts
only that one. The installer makes it. By hand, in WampServer:

```powershell
$apache = 'C:\wamp64\bin\apache\apache2.4.x'
& "$apache\bin\openssl.exe" req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -sha256 -days 3650 `
    -config "$apache\conf\openssl.cnf" -subj "/CN=origin" -addext "basicConstraints=critical,CA:FALSE" `
    -addext "extendedKeyUsage=serverAuth" -addext "authorityKeyIdentifier=keyid:always" `
    -keyout origin-key.pem -out origin-cert.pem
```

These are the same fields as in the installers. `CA:FALSE`, because Firefox does not let an authority's certificate shown by a server through at all.
No `keyUsage`, because an older OpenSSL on the VPS would not trust it. Only `origin-cert.pem` goes to the VPS, never the key.

**Port 443 for the VPS only.** Scanners of the internet visit every address every few days and record certificates. So the firewall lets in the VPS
alone, and the certificate does not hold the domain. On Windows the general “Apache HTTP Server” rules have to be switched off as well, because rules
that allow add up. From another network `curl -vk https://198.51.100.7/` should end with a timeout.

### The VPS

Debian, `a2enmod proxy proxy_http ssl headers setenvif`. First port 80 and the certificate:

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

Then port 443:

```apache
<VirtualHost *:443>
    ServerName media.example.org

    SSLEngine on
    SSLCertificateFile    /etc/letsencrypt/live/media.example.org/fullchain.pem
    SSLCertificateKeyFile /etc/letsencrypt/live/media.example.org/privkey.pem
    Header always set Strict-Transport-Security "max-age=31536000"

    # The page for when the house does not answer; it stands here, not at home.
    Alias /maintenance.html /var/www/tryhackx-media/maintenance.html
    <Directory /var/www/tryhackx-media>
        Options None
        AllowOverride None
        Require all granted
    </Directory>
    ErrorDocument 502 /maintenance.html
    ErrorDocument 503 /maintenance.html
    ErrorDocument 504 /maintenance.html

    # To the house over HTTPS, checked against one certificate.
    SSLProxyEngine On
    SSLProxyVerify require
    SSLProxyVerifyDepth 1
    SSLProxyCACertificateFile /etc/apache2/tryhackx-media/origin.crt
    SSLProxyCheckPeerName off
    SSLProxyCheckPeerCN off
    SSLProxyCheckPeerExpire on
    SSLProxyProtocol all -SSLv3 -TLSv1 -TLSv1.1

    # The VPS says who the visitor is; what the visitor sent about it is dropped.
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

Worth knowing:

- The route of files has a line of its own and has to stand **above** `ProxyPass /`. A film is one long request, hence the hour, and `nocanon` leaves the
  characters of the ticket alone.
- A minute for the rest is a reserve for compatibility mode, which starts FFmpeg before it sends the first byte.
- **No `ProxyErrorOverride On`.** It replaces every answer with an error code, also those the page reads.
- Another proxy than Apache has to do the same: set `X-Forwarded-For` and `X-Forwarded-Proto` itself, delete those from the visitor, pass `Host` on, and
  stand in between instead of redirecting.

### When the home address changes

Set up dynamic DNS and give the name instead of the address in the `ProxyPass` lines, with `addressttl=300`: the VPS then checks it every five minutes.
An older Apache does not know it and has to be reloaded by a timer. `vps-setup.sh` does one or the other by itself. The firewall and `trusted` at home
depend on the address of the VPS, so this does not concern them.

### What could give the home address away

The page and the e-mails use only the address in `base_url`. What is left lies outside the server: a DNS record that points at the house, an open port
with a certificate carrying the name of the page, and other services on the same line, such as mail sent directly.

## Before you call it working

1. `https://your.host/` loads and **lets you sign in**.
2. `http://your.host/` **redirects** to HTTPS.
3. A track **plays**, and a file **downloads**.
4. `https://your.host/media-transfer/health/ready` answers **403**, not `ready`. If not, check the order in the file of the route: the block that closes
   the service's state has to stand **after** the one that opens the route, because a later `Require` replaces an earlier one.
5. Signing up a new account ends with an e-mail and a **link that works**.
6. A few wrong passwords from one address limit only that address. If they limit everybody, correct `[proxy] trusted`.
7. On a phone the page **can be installed**, and without a network it says so.
8. Only with packs of your own (`VENDOR.md`): the address of any file under `/assets/milkdrop/` or `/assets/avs/`, opened in a private window after
   the first sign-in, answers **403**. When it gives the file, the path at `TRYHACKX_PACKS_KEY` in the Apache file is not the folder of the sessions.

## A watcher from outside

When the power, the connection or the computer at home goes down, nothing at home can say so. A service that looks at the site from
elsewhere every few minutes (UptimeRobot, for one) can. Give it this address and let it watch the status code:

```text
https://YOUR-SITE/media-next-api?action=health
```

`200` means that the site, the database and the media service answer, and `503` that one of them does not. The answer says nothing more to
strangers; what exactly has stopped is in the error log of the web server.
