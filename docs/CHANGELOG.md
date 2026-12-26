# Dziennik zmian

Najwyżej kilkanaście linii na wydanie: co zauważy użytkownik i co trzeba zrobić przy aktualizacji.

## Niewydane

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
