# Wydanie wersji

Dla osoby, która wydaje program. Kopia zapasowa serwera i jej odtworzenie: `BACKUP.md`.

**Kod jest publiczny, wartości są prywatne, sekrety są zaszyfrowane.** Nic, co jest hasłem albo
kluczem, nie trafia do żadnego repozytorium gita w czystej postaci, także prywatnego.

## Co jest wydaniem

- tag `vX.Y.Z` w publicznym repozytorium;
- **GitHub Release** z czterema plikami: `TryHackX-Media-Server-X.Y.Z-windows.zip` (to, co użytkownik
  rozpakowuje i uruchamia przez `Zainstaluj.cmd`), `TryHackX-Media-Server-X.Y.Z-debian.tar.gz`
  (to samo dla Debiana: `sudo bash zainstaluj-debian.sh`) i ich sumy kontrolne (`….sha256`);
- rozdział wydania w `CHANGELOG.md`.

Paczka dla Debiana niesie zbudowany front, więc na serwerze nie trzeba Node.js. Wdrażanie z klona
(`git clone` i `scripts/release-debian.sh --build-frontend`) zostaje jako ścieżka ręczna
z `INSTALL-DEBIAN.md`.

## Wydanie krok po kroku

**1. Numer wersji — cztery miejsca, jedna liczba.**

```powershell
# pyproject.toml:               version = "X.Y.Z"
# src/media_server/__init__.py: __version__ = "X.Y.Z"
cd frontend
npm version X.Y.Z --no-git-tag-version      # package.json i oba wpisy w package-lock.json
cd ..
.venv\Scripts\python.exe -m pytest tests\test_version.py -q
```

`tests/test_version.py` nie przepuści wydania, w którym te miejsca się różnią (tak wyszło `v0.1.1`).

**2. `docs/CHANGELOG.md`** — rozdział „Niewydane” dostaje numer i datę: najwyżej kilkanaście linii o tym, co
zauważy użytkownik i co ma zrobić przy aktualizacji. Ten sam tekst jest opisem wydania (`--notes-file`).

**3. Bramka z audytem zależności:**

```powershell
.venv\Scripts\python.exe scripts\check.py --audit
```

**4. Commit i push** (robi je właściciel), potem **zielone CI** na tym commicie. Wydaje się
commit, który CI widziało, a nie stan katalogu roboczego.

**5. Czysty klon i build frontu.** To jest krok, którego nie wolno skrócić:

```powershell
git clone https://github.com/<konto>/media-server.git C:\wydanie\media-server
cd C:\wydanie\media-server
git checkout <commit z kroku 4>
cd frontend
npm ci
npm run build
cd ..
```

**Dlaczego nie z katalogu roboczego.** Build frontu bierze wszystko, co leży w
`frontend/vendor/`: licencjonowaną kopię Font Awesome Pro, paczki presetów i shadery na
licencjach niekomercyjnych, własne logo. Na własnym serwerze to jest w porządku; w publicznej
paczce byłoby naruszeniem licencji — a `public/assets/build` jest ignorowane przez gita, więc
żaden skan repozytorium tego nie zobaczy. W czystym klonie `frontend/vendor/` nie istnieje,
więc build zawiera wyłącznie to, co jest w repozytorium. `package-release.py` pilnuje tego sam:
**odmawia**, gdy w drzewie jest niepusty `frontend/vendor/` albo gdy w buildzie są czcionki
Pro (`assets/iconpacks/`).

**6. Paczka:**

```powershell
python scripts\package-release.py --platform all --list   # co wchodzi (+), co zostaje (-) i dlaczego, dla obu systemów
python scripts\package-release.py --platform all          # dist\…-windows.zip i dist\…-debian.tar.gz, każda z .sha256
```

Bez `--platform` powstaje sama paczka dla Windows; `--platform debian` — sama dla Debiana. Obie
są sprawdzane w całości (wymagane pliki, sekrety), zanim powstanie pierwsza.

Skrypt potrzebuje tylko biblioteki standardowej, więc w czystym klonie wystarczy systemowy
Python. Paczka jest powtarzalna: z tego samego commita i tego samego buildu frontu powstaje ten
sam plik i ta sama suma, niezależnie od ustawień gita (wpisy są posortowane i noszą datę commita;
skrypty Windows mają końce linii CRLF, każdy inny plik tekstowy LF, a w paczce dla Debiana skrypty
`.sh` są wykonywalne i wszystko należy do roota).

**7. Sprawdzenie paczki — z rozpakowanego ZIP-a, nie z klona:**

```powershell
Expand-Archive dist\TryHackX-Media-Server-X.Y.Z-windows.zip C:\wydanie\proba
cd C:\wydanie\proba\TryHackX-Media-Server-X.Y.Z
.\Zainstaluj.cmd -Preview -ScreenshotDir C:\wydanie\zrzuty      # wszystkie strony kreatora jako PNG
.\Zainstaluj.cmd -DryRun                                        # cała ścieżka bez żadnej zmiany
certutil -hashfile ..\..\media-server\dist\TryHackX-Media-Server-X.Y.Z-windows.zip SHA256
```

Przed większym wydaniem: pełna instalacja kreatorem na czystej maszynie (albo maszynie
wirtualnej) z WampServerem — to jedyny test, który przechodzi przez UAC, pobieranie zależności
i prawdziwy restart Apache.

Paczka dla Debiana — na maszynie (wirtualnej) z Debianem 13, też z rozpakowanego archiwum:

```bash
sha256sum -c TryHackX-Media-Server-X.Y.Z-debian.tar.gz.sha256
tar xzf TryHackX-Media-Server-X.Y.Z-debian.tar.gz && cd TryHackX-Media-Server-X.Y.Z
bash zainstaluj-debian.sh --dry-run --answers installer/debian/examples/answers-standalone.toml   # nic nie zmienia, bez roota
sudo bash zainstaluj-debian.sh                                                                     # pełna instalacja
```

Na Windowsie tej paczki uruchomić się nie da; to, co da się sprawdzić bez Debiana (generatory,
tryb próbny na atrapach poleceń systemu), robi `tests/test_debian_installer.py`.

**8. Tag i wydanie** — w klonie repozytorium z kroku 5 (`C:\wydanie\media-server`), nie w folderze
rozpakowanej paczki z kroku 7 (tam nie ma `.git`):

```powershell
cd C:\wydanie\media-server
git tag -a vX.Y.Z -m "TryHackX Media Server X.Y.Z"
git push origin vX.Y.Z
gh release create vX.Y.Z `
    dist\TryHackX-Media-Server-X.Y.Z-windows.zip `
    dist\TryHackX-Media-Server-X.Y.Z-windows.zip.sha256 `
    dist\TryHackX-Media-Server-X.Y.Z-debian.tar.gz `
    dist\TryHackX-Media-Server-X.Y.Z-debian.tar.gz.sha256 `
    --title "TryHackX Media Server X.Y.Z" --notes-file notatki-wydania.md
```

Bez `gh`: strona repozytorium → Releases → „Draft a new release”, wybrać tag, przeciągnąć
wszystkie cztery pliki. W notatkach wydania warto podać sumę SHA-256 także tekstem.

**9. Po wydaniu:** pobrać ZIP ze strony wydania na inną maszynę, porównać sumę
(`certutil -hashfile … SHA256`), usunąć `C:\wydanie`.

**Suma to nie podpis.** Plik `.sha256` leży obok archiwum, więc ktoś, kto podmieni archiwum na
stronie wydania, podmieni i sumę — chroni przed uszkodzeniem, nie przed podmianą. Gdy wydania
mają trafiać do obcych: podpisany tag (`git tag -s`, klucz GPG albo SSH podpięty do konta GitHub
— strona tagu pokaże „Verified”) i podpis samej sumy, np. `ssh-keygen -Y sign -n file -f
~/.ssh/klucz-wydan …sha256` albo `minisign -S -m …sha256`, z kluczem publicznym opublikowanym
w README. Do tej pory sumę warto podawać także w notatkach wydania (krok 8): podmiana obu miejsc
naraz jest trudniejsza.

### Co trafia do paczki

To, co pokazałby git (`git ls-files --cached --others --exclude-standard`), **plus** zbudowany
front (`public/assets/build`), **minus**:

| Pominięte | Powód |
|---|---|
| `frontend/` | źródła frontu — w paczce jest gotowy build |
| `tests/`, `installer/tests/`, `.github/` | testy i CI |
| `docs/RELEASE.md` | ten opis: dla osoby, która wydaje program |
| `scripts/check.py`, `scripts/lock-deps.py`, `scripts/package-release.py`, `requirements-dev.*`, `requirements-build.txt`, `.editorconfig`, `.gitattributes`, `.gitignore` | narzędzia programisty |
| `scripts/*-debian.sh`, `deploy/systemd/`, `deploy/fail2ban/`, `zainstaluj-debian.sh`, `installer/debian/` | należą do Debiana — są tylko w paczce `-debian.tar.gz` |
| `Zainstaluj.cmd`, `Install.cmd`, `installer/Setup.ps1`, `installer/lib/`, `installer/lang/`, `installer/examples/`, `scripts/*-windows.ps1`, `scripts/*-windows.bat`, przykład dla WAMP-a | należą do Windows — są tylko w paczce `-windows.zip` |

Części wspólne — sam serwer, pomocnik obu instalatorów (`installer/helper.py`,
`installer/setup_helper/`) i szablony paczki dla VPS (`installer/templates/vps/`) — są w obu
paczkach: ten sam commit daje ten sam serwer na obu systemach.

Prywatna konfiguracja, klucze, dzienniki, pamięć podręczna i notatki robocze są ignorowane
przez gita, więc nie wchodzą z definicji — a skrypt i tak sprawdza: odmawia zbudowania paczki,
gdy wybrany plik wygląda na sekret po nazwie (`*.local.toml`, `*.pem`, `*.key`…) albo po treści
(te same wzorce, co krok `secrets` bramki), albo zawiera wartość skopiowaną z
`config/config.local.toml` tej maszyny. **W czystym klonie z kroku 5 tego pliku nie ma**, więc
porównanie wartości nie ma z czym porównać i działają tylko wzorce. Dlatego krok 3 (bramka
z `secrets`) idzie w katalogu roboczym, gdzie prywatna konfiguracja jest — przed commitem.
