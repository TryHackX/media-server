# Polecenia serwera / Server commands

**Windows**, w folderze serwera (in the server's folder):

```powershell
.venv\Scripts\media-server.exe check
```

**Debian:**

```bash
sudo media-server check
```

Tabela podaje to, co stoi po `media-server`. The table gives what follows `media-server`.

| Polecenie | Co robi | What it does |
|---|---|---|
| `check` | sprawdza ustawienia i foldery, a z `--database` także bazę | checks the settings and the folders, with `--database` the database too |
| `migrate` | zakłada tabele i zmienia je po aktualizacji. Na Windows dodaj `--as-user root`, bo konto programu nie ma do tego prawa | creates the tables and changes them after an update. On Windows add `--as-user root`: the program's own account may not |
| `account-create --username NAZWA` | zakłada konto administratora i pyta o hasło (od 12 znaków). `--role admin` albo `--role user` daje mniej praw | creates an administrator and asks for a password (12 characters or more). `--role admin` or `--role user` gives fewer rights |
| `account-password --username NAZWA` | ustawia nowe hasło, wylogowuje konto ze wszystkich urządzeń i unieważnia wysłane linki | sets a new password, signs the account out everywhere and voids the links mailed to it |
| `roots list` | pokazuje foldery z mediami i ich rodzaje | lists the media folders and their kinds |
| `roots sync --kind music=music --kind movies=movies` | zapisuje, co jest w którym folderze (`music`, `movies` albo `mixed`), bez skanowania | records what each folder holds (`music`, `movies` or `mixed`) without scanning it |
| `maintenance` | robi od razu cały nocny przebieg. `--only metadata` robi jedną jego część | does the whole nightly run now; `--only metadata` does one part of it |
| `scan --root music --kind music` | pokazuje, co się zmieniło w folderze. `--apply` zapisuje to w bibliotece, `--metadata` dodaje nowe pliki do odczytu | shows what changed in a folder; `--apply` saves it, `--metadata` queues new files for reading |
| `metadata-worker --limit 500` | odczytuje tagi muzyki i dane filmów z kolejki | reads music tags and film details from the queue |
| `title-worker --root movies` | szuka gatunków i lat filmów w Filmwebie | looks up genres and years of films on Filmweb |
| `join-moved` | pokazuje oceny, które zostały przy dawnych nazwach plików. `--apply` łączy je z plikami | lists ratings left behind under former file names; `--apply` joins them to the files |
| `cache-prune` | pokazuje miniatury, napisy i zamienione utwory plików, których już nie ma. `--apply` je usuwa | lists thumbnails, subtitles and converted music of files that are gone; `--apply` removes them |
| `serve` | uruchamia usługę w tym oknie. Zwykle robi to system | runs the service in this window; normally the system does it |
| `token file music "Artysta/Album/utwor.flac" --inline` | bilet do jednego pliku, do szukania usterek | a ticket for one file, for finding faults |
| `token archive --item "music=Artysta/Album"` | bilet do archiwum ZIP | a ticket for a ZIP archive |

Każde polecenie z `--help` wypisuje wszystkie swoje opcje. Every command lists its options with `--help`.

- **Hasła** nie podaje się w wierszu polecenia. Program o nie pyta, a skrypt podaje je w pierwszej linii wejścia,
  z `--password-stdin`. A password never goes on the command line: the program asks for it, and a script
  passes it on the first line of standard input with `--password-stdin`.
- **Konta** potrzebują PHP, bo ono liczy skrót hasła. W WampServerze wskaż je sam:
  `--php C:\wamp64\bin\php\php8.x.y\php.exe`. The account commands need PHP; with WampServer name it with
  `--php`.
- Drugi skan, odczyt plików albo szukanie tytułów w tym samym czasie tylko odmówi. A second scan, reading or
  title lookup at the same time simply refuses.
