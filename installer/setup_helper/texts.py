"""What the helper says to whoever runs an installer, in their language.

The code holds the Polish sentence, this table its English. Both installers put their language into
MEDIA_SERVER_LANGUAGE, which every program they start inherits, and show a refusal as it comes.
"""
from __future__ import annotations

import os


def language() -> str:
    return "en" if os.environ.get("MEDIA_SERVER_LANGUAGE") == "en" else "pl"


def say(text: str, /, **values: object) -> str:
    """One sentence in the installer's language; ``{name}`` is filled in from ``values``."""
    template = ENGLISH[text] if language() == "en" else text
    return template.format(**values) if values else template


ENGLISH = {
    # what is in the way of an answer
    "„{name}” to adres IP, a certyfikat wystawia się na nazwę — podaj domenę, np. media.example.org":
        '"{name}" is an IP address, and a certificate is made out to a name. Give a domain, for example media.example.org',
    "„{name}” nie jest poprawną nazwą hosta": '"{name}" is not a valid host name',
    "„{name}” nie jest poprawną nazwą hosta (oczekiwano np. media.example.org)": '"{name}" is not a valid host name (expected, for example, media.example.org)',
    "„{raw}” nie jest adresem IP": '"{raw}" is not an IP address',
    "Podaj co najmniej jeden adres VPS": "Give at least one address of the VPS",
    "Adres domowy i adres VPS są takie same — to muszą być dwie różne maszyny": "The home address and the address of the VPS are the same; they must be two different machines",
    "„{address}” nie jest adresem, pod którym VPS znajdzie komputer w domu": '"{address}" is not an address at which the VPS finds the computer at home',
    "„{address}” nie jest adresem IP ani nazwą hosta (np. 203.0.113.10 albo dom.example.org)":
        '"{address}" is neither an IP address nor a host name (for example 203.0.113.10 or home.example.org)',
    "„{acme_email}” nie wygląda na adres e-mail (potrzebny dla Let's Encrypt)": '"{acme_email}" does not look like an e-mail address (Let\'s Encrypt needs one)',
    "Tryb przez VPS wymaga co najmniej jednego adresu VPS": "The mode through a VPS needs at least one address of the VPS",
    "Tryb z HTTPS wymaga pliku certyfikatu i pliku klucza": "A mode with HTTPS needs a certificate file and a key file",
    "Port usługi musi mieścić się w zakresie 1..65535": "The port of the service must be between 1 and 65535",
    "Należy skonfigurować co najmniej jedno źródło mediów": "At least one media folder has to be configured",
    "Ścieżka źródła {root_id} musi być bezwzględna": "The path of the folder {root_id} must be absolute",
    "Identyfikator źródła występuje dwa razy: {root_id}": "The identifier of a folder occurs twice: {root_id}",
    "Niepoprawny identyfikator źródła: {root_id!r}": "Not a valid identifier of a folder: {root_id!r}",
    "Nieznany rodzaj źródła: {kind}": "Unknown kind of folder: {kind}",
    "Nieznany tryb dostępu: {mode}": "Unknown access mode: {mode}",
    "base_url musi być pełnym adresem albo ścieżką zaczynającą się od /": "base_url must be a full address or a path that starts with /",
    "Nazwy „{common_name}” nie da się wpisać do certyfikatu": 'The name "{common_name}" cannot be written into a certificate',
    # the answers file
    "Nie można odczytać pliku odpowiedzi: {exc}": "The answers file cannot be read: {exc}",
    "Plik odpowiedzi musi być zapisany w UTF-8": "The answers file must be saved as UTF-8",
    "Plik odpowiedzi nie jest poprawnym {kind}: {exc}": "The answers file is not valid {kind}: {exc}",
    "Plik odpowiedzi musi być obiektem (tabelą)": "The answers file must be an object (a table)",
    # the private configuration
    "Konfiguracja": "The configuration",
    "Konfiguracja migracji": "The migration configuration",
    "Wynik edycji": "The result of the edit",
    "Nie można odczytać konfiguracji: {exc}": "The configuration cannot be read: {exc}",
    "{what} nie jest poprawnym TOML: {exc}": "{what} is not valid TOML: {exc}",
    "{what} nie ma sekcji [database]": "{what} has no section [database]",
    "Konfiguracja migracji nie pasuje do konfiguracji usługi — odtwórz ją instalatorem":
        "The migration configuration does not match the one of the service. Run the installer to make it again",
    "[{table}] nie jest tabelą": "[{table}] is not a table",
    "Tabela [roots] zapisana wprost nie jest obsługiwana — użyj [roots.<id>]": "A [roots] table written inline is not supported; use [roots.<id>]",
    "Linia {number}: tablice tabel ([[...]]) nie są obsługiwane": "Line {number}: arrays of tables ([[...]]) are not supported",
    "Linia {number}: wieloliniowe ciągi nie są obsługiwane": "Line {number}: strings over several lines are not supported",
    "Niepoprawna nazwa klucza: {key!r}": "Not a valid key name: {key!r}",
    "Niepoprawna nazwa tabeli: {table!r}": "Not a valid table name: {table!r}",
    "Nieobsługiwany typ wartości: {kind}": "A type of value that is not supported: {kind}",
    "Wartość zawiera znak sterujący": "The value contains a control character",
    "Edycja zmieniłaby coś poza tym, o co poproszono (tabele: {tables})": "The edit would change something it was not asked to change (tables: {tables})",
    "[roots.{root_id}] usunięte": "[roots.{root_id}] removed",
    "[roots.{root_id}] dodane: {path}": "[roots.{root_id}] added: {path}",
    "[roots.{root_id}] zmienione: {path}": "[roots.{root_id}] changed: {path}",
    "[{name}] {key} usunięte": "[{name}] {key} removed",
    # the database
    "Nazwy „{name}” nie da się użyć w bazie (litery, cyfry i podkreślenie)": 'The name "{name}" cannot be used in the database (letters, digits and underscores)',
    "Hasło bazy zawiera znak sterujący": "The database password contains a control character",
    "Konto bazy bez hasła nie zostanie utworzone": "No database account is created without a password",
    # Apache
    "Ścieżki nie da się zapisać w konfiguracji Apache: {path!r}": "The path cannot be written into the Apache configuration: {path!r}",
    "Ścieżki nie da się zapisać w konfiguracji Apache: {value!r}": "The path cannot be written into the Apache configuration: {value!r}",
    "Ścieżka instalacji zawiera znaki spoza ASCII — Apache z WAMP-a nie przeczyta jej pewnie":
        "The installation path contains characters outside ASCII, and WampServer's Apache may not read it",
    "W httpd-vhosts.conf nie ma hosta wirtualnego na porcie 80 z linią DocumentRoot — kreator nie wie, którą linię zmienić":
        "httpd-vhosts.conf has no virtual host on port 80 with a DocumentRoot line, so the wizard does not know which line to change",
    "Szablon Apache nie ma dokładnie jednej linii Define TRYHACKX_MEDIA_ROOT": "The Apache template does not have exactly one line Define TRYHACKX_MEDIA_ROOT",
    "Szablon Apache ma {grants} reguł „Require all granted”, oczekiwano 4": 'The Apache template has {grants} rules "Require all granted", and 4 were expected',
    "Szablon Apache nie ma dwóch linii trasy transferu na porcie 8765": "The Apache template does not have two lines of the transfer route on port 8765",
    "Przykład {what} ma {found} reguł „{marker}”, oczekiwano {expected}": 'The example {what} has {found} rules "{marker}", and {expected} were expected',
    "Przykład media-next.conf nie zawiera aliasu mostu (/media-next-api)": "The example media-next.conf has no alias of the bridge (/media-next-api)",
    "Przykład media-next.conf nie przekazuje mostowi ścieżki konfiguracji": "The example media-next.conf does not give the bridge the path of the configuration",
    "Przykład media-transfer.conf ma już otwartą regułę — instalator nie wie, którą zamknąć":
        "The example media-transfer.conf already has an open rule, so the installer does not know which one to close",
    "Przykład media-transfer.conf nie ma dwóch linii trasy transferu na porcie 8765": "The example media-transfer.conf does not have two lines of the transfer route on port 8765",
    "Przykład media-transfer.conf: blok zamykający trasy wewnętrzne musi stać po otwierającym":
        "The example media-transfer.conf: the block that closes the internal routes must stand after the one that opens them",
    # the bundle for the VPS
    "Certyfikat serwera domowego jest uszkodzony": "The certificate of the home server is damaged",
    "Plik certyfikatu serwera domowego nie zawiera certyfikatu PEM": "The certificate file of the home server holds no PEM certificate",
    "Nieznana platforma serwera domowego: {platform}": "Unknown platform of the home server: {platform}",
    "Nieznany język paczki: {language}": "Unknown language of the bundle: {language}",
    "Niedozwolone znaki w danych paczki": "The data of the bundle contain characters that are not allowed",
    "Szablon {name}: brak wartości dla {{{{{key}}}}}": "Template {name}: no value for {{{{{key}}}}}",
    "Wartości {key} nie da się bezpiecznie zapisać w skrypcie dla VPS": "The value of {key} cannot be written safely into the script for the VPS",
    "Wartości {key} nie da się zapisać w komentarzu skryptu dla VPS": "The value of {key} cannot be written into a comment of the script for the VPS",
    "Plik {name} zawiera linię, która zakończyłaby go w skrypcie przedwcześnie": "The file {name} contains a line that would end it too early inside the script",
    "Skrypt dla VPS nie zawiera pliku {name}": "The script for the VPS does not contain the file {name}",
    # between an installer and its helper
    "Stan instalacji nie może zawierać pola „{forbidden}”": 'The record of the installation must not contain the field "{forbidden}"',
    "Brak pola „{key}” w żądaniu": 'The request lacks the field "{key}"',
    "Brak pola {key} w żądaniu": "The request lacks the field {key}",
    "Nie znaleziono {script}": "{script} was not found",
    "Nieznane polecenie: {command}": "Unknown command: {command}",
    "Żądanie jest nieczytelne: {exc}": "The request cannot be read: {exc}",
    "Żądanie nie jest poprawnym JSON: {exc}": "The request is not valid JSON: {exc}",
    "Żądanie musi być obiektem JSON": "The request must be a JSON object",
}
