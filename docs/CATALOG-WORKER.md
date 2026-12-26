# Worker katalogu mediów

Worker działa jako osobne polecenie Pythona, poza obsługą HTTP, Apache i PHP. Jego zadaniem jest
przyrostowe wykrywanie plików oraz zapis gotowego katalogu do wspólnej bazy MySQL/MariaDB. Nie
modyfikuje plików multimedialnych.

## Skan krok po kroku

Zwykle robi to nocny przebieg. Ręcznie (jak uruchamiać polecenia na każdym systemie: `COMMANDS.md`):

```text
media-server scan --root music --kind music                        co się zmieniło, bez zapisu
media-server scan --root music --kind music --metadata --apply     zapis i kolejka odczytu
media-server metadata-worker --limit 500                           odczyt plików z kolejki, muzyki i filmów
```

Bez `--apply` wynik JSON pokazuje tylko, ile plików jest nowych, zmienionych, niezmienionych,
przeniesionych, brakujących i pominiętych.

## Co czyta worker

| Rodzaj | Czytnik | Zapisuje |
|---|---|---|
| audio | Mutagen (tagi), a czego nie zna on, to `ffprobe` | `title`, `artist`, `album`, `duration_ms`, `audio_codec`, `release_year`, `metadata_json.audio` |
| wideo | `ffprobe` | `duration_ms`, `video_width`, `video_height`, `video_codec`, `audio_codec`, `frame_rate`, `is_hdr`, `metadata_json.video` |

`ffprobe` jest brany z katalogu skonfigurowanego FFmpeg (`stereo.ffmpeg_path`); bez niego zadania
wideo czekają, a kolejka audio pracuje dalej. Mutagen czyta w jednym procesie potomnym, wymienianym
po awarii i co 2000 plików, a `ffprobe` jest osobnym procesem z natury: uszkodzony kontener nie
zatrzymuje workera, a przekroczony czas kończy tylko to jedno zadanie.

Tag usunięty z pliku znika z biblioteki przy następnym odczycie, a tytuł wraca do nazwy pliku.
Dotyczy to tylko wartości, które wcześniej przyszły z tagów (`metadata_json.audio.tagged`); dane
z innego źródła, na przykład z dawnego importu, zostają.

HDR rozpoznajemy po krzywej przenoszenia (`smpte2084`, `arib-std-b67`); samo `bt2020`
liczy się dopiero razem z głębią 10/12 bitów. Okładka osadzona w pliku też jest strumieniem wideo;
poznaje się ją po `disposition.attached_pic`, a nie po kodeku, bo w Motion JPEG kręciły dawne aparaty.

Skan porównuje `size + mtime`, a otwiera tylko pliki bez odcisku zawartości (`fingerprint.py`, dwa
krótkie odczyty). Żeby wymusić ponowny odczyt po zmianie tego,
**co** wyciągamy z pliku (a nie samego pliku), obie sekcje mają wersję: `metadata_json.audio.schema`
i `metadata_json.video.schema`. Podniesienie `PROBE_SCHEMA` w `probe.py` sprawia, że najbliższy skan
z `--metadata` zakolejkuje wszystkie filmy ponownie, mimo niezmienionych plików.

## Gwarancje bezpieczeństwa

- skan nie podąża za symlinkami, junctionami ani innymi reparse pointami wewnątrz źródła;
- skonfigurowany katalog główny jest kanonizowany i musi istnieć;
- nie są skanowane katalogi `sources` ani `soucres` jako część repozytorium; worker widzi tylko
  jawnie skonfigurowane źródło;
- pojedynczy root chroni blokada doradcza bazy, więc dwa procesy nie zapisują go równocześnie;
- rekordy są zapisywane porcjami, a brakujące pliki są oznaczane dopiero po pełnym, udanym skanie;
- folder, którego nie da się otworzyć, jest pomijany i wypisany, a jego pliki zostają w bibliotece bez
  zmian; tak samo folder, którego przez chwilę nie było. Gdy katalog główny jest po skanie innym
  katalogiem niż na początku (odłączony dysk), skan kończy się błędem i niczego nie ukrywa;
- przerwanie procesu zapisuje status `failed` albo `cancelled` i nie uruchamia etapu oznaczania braków;
- kosze, miniatury i foldery systemowe (`#recycle`, `@eaDir`, `.Trash-1000`, `WindowsApps`…) nie są
  częścią biblioteki;
- pusty wcześniej niepusty root oraz utrata większości dużego katalogu są domyślnie blokowane.
  Flagi `--allow-mass-missing` wolno użyć tylko po sprawdzeniu montowania dysku i raportu dry-run;
- „usunięcie” jest miękkie: rekord otrzymuje `catalog_status = missing` oraz `deleted_at`.
  Dane ocen i odtworzeń nie są kasowane.

## Plik pod nową nazwą

Skan zna plik po ścieżce. Gdy jednego znanego pliku nie ma na miejscu, a jeden nowy ma tę samą
zawartość (rozmiar oraz pierwsze i ostatnie 64 KiB), stary wiersz dostaje nową ścieżkę i zachowuje
numer, a z nim oceny, postęp, playlisty, poprawki i okładki (`moved.py`). Folder, którego wszystkie
pliki trafiły do jednego nowego folderu, też zachowuje numer, więc działają linki gości i zapamiętane
kolejki. Gdy takich samych plików jest kilka, skan nie zgaduje: wypisuje je, a oceny zostają przy
dawnym wpisie. Plik, w którym zmieniono też tagi, ma inną zawartość, więc jest nowy.

Oceny, które zostały po zmianach nazw sprzed tej wersji i po bibliotekach dodanych od nowa, łączy
osobne polecenie. Najpierw pokazuje listę, co z czym połączy i czego nie ruszy:

```text
media-server join-moved
media-server join-moved --apply
```

Przed `--apply` zrób kopię bazy (`scripts\secret-backup.py database`): połączenie cofa tylko ona.

## Wydajność

Worker katalogu używa `os.scandir`, statystyk systemu plików i porównań `size + mtime_ns`.
Skan nie czyta całych plików i nie uruchamia parsera tagów. Operacje bazy są
wykonywane w porcjach; domyślnie po 500 rekordów, z zakresem `--batch-size 10..5000`.

Aktualnie obsługiwane są typowe kontenery audio dla roota `music` oraz wideo dla `movies`.
Root `mixed` przyjmuje oba typy. Obrazy (okładki, plakaty) i bezpieczne pliki pomocnicze
(napisy, `.nfo`, `.cue`) są zapisywane jako elementy o `media_kind` `image` / `other` i liczone
w raporcie skanu (`images`, `auxiliary`); nie są odtwarzane, ale służą jako podglądy folderów.

## Stan skanu

Każdy zapisujący przebieg ma rekord w `catalog_scans`:

- `running` — proces pracuje;
- `completed` — cały root odczytano, a etap braków zakończył się atomowo;
- `failed` — skan lub baza zgłosiły błąd;
- `cancelled` — proces przerwano; wiersz zostawiony przez wyłączoną usługę zamyka następny skan.

`error_count` liczy pominięte pliki i foldery, a `error_text` ma po jednej linii na rzecz do pokazania
w panelu: zdanie i, po tabulatorze, czego dotyczy.

Kolejka używa `background_jobs` ze stanami `queued`, `running`, `done` i `failed`.
Klucz zadania obejmuje identyfikator pliku, jego mtime i wersję odczytu, dzięki czemu powtórny skan
nie tworzy duplikatów.

Błąd jednego pliku, także wartość, której baza nie przyjmie, kończy tylko jego zadanie. Plik wraca
do kolejki sam po godzinie, 6 godzinach, dobie i 3 dniach, a potem czeka na przycisk „Spróbuj
ponownie”. Zadanie, na którym przebieg urwał się trzy razy, też staje się nieudane. Nieudane zadania
plików, których nie ma już w bibliotece, znikają. Cały przebieg kończy tylko baza, która nie odpowiada.

## Harmonogram

Jedno polecenie robi cały przebieg: `media-server maintenance` — skan każdego skonfigurowanego
źródła, cała kolejka metadanych, porcja gatunków filmów i zapominanie dawnych śladów logowań, w tej
kolejności. Odczyt plików kończy się z kolejką albo po dwóch godzinach (`--metadata-minutes`), a reszta
czeka na następną noc; krótszą porcję ustawia `--metadata-limit`. Błąd jednego kroku nie przerywa
pozostałych: awaria Filmwebu nie ma prawa wstrzymać kolejki odczytu plików. Rodzaj źródła bierze
się z `media_roots`, więc źródło, którego nikt jeszcze nie skanował, jest **pomijane z powodem**,
a nie zgadywane z nazwy. Kod wyjścia jest niezerowy, gdy którykolwiek krok zawiódł.

Uruchamianie: na Debianie timer `tryhackx-media-maintenance.timer` (usługa `oneshot`), na Windows
zadanie „TryHackX Media Maintenance” z `scripts\run-maintenance-windows.ps1`. Skan, metadane i tytuły
mają własne blokady w bazie, więc drugi przebieg tylko odmówi. Harmonogram pilnuje, żeby przebiegi
w ogóle się nie nakładały.

Żadnego z workerów nie wolno uruchamiać w PHP ani wewnątrz żądania użytkownika.

## Znane ograniczenia i następny krok

Kolejkę można opróżnić poleceniem `metadata-worker` albo w panelu (Indeksowanie → „Kolejka odczytu
plików”), porcjami albo w całości. Drugie kliknięcie w trakcie pracy dostaje `409`, bo jednocześnie
pracuje jeden worker. Odczyt jednego filmu trwa około 0,1 s, a utworu kilka milisekund. Okładki filmów
wyciągane z pliku pozostają do zrobienia.

