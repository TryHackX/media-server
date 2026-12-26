#!/usr/bin/env bash
# Releases and updates on Debian: one folder per version, and the link `current` moves only when the new one is
# installed, started and answers.
#
#   sudo scripts/release-debian.sh --build-frontend --migrate
#   sudo scripts/release-debian.sh --rollback
#   scripts/release-debian.sh --list
#
#   /opt/tryhackx-media-server/releases/YYYYMMDD-HHMMSS   one release, read-only for the service
#   /opt/tryhackx-media-server/current, previous          links to releases
#   /var/lib/tryhackx-media-server                        the cache, linked in as runtime/
#   /var/log/tryhackx-media-server                        logs, linked in as logs/
#   /etc/tryhackx-media-server/config.local.toml          the private configuration
set -euo pipefail

PREFIX="/opt/tryhackx-media-server"
CONFIG="/etc/tryhackx-media-server/config.local.toml"
MIGRATE_CONFIG=""
STATE_DIR="/var/lib/tryhackx-media-server"
LOG_DIR="/var/log/tryhackx-media-server"
BACKUP_DIR="/var/backups/tryhackx-media-server/database"
SERVICE="tryhackx-media-transfer"
SERVICE_USER="www-data"
SERVICE_GROUP="www-data"
SOURCE=""
KEEP=3
HEALTH_URL=""
HEALTH_TIMEOUT=60
BUILD_FRONTEND=0
DO_MIGRATE=0
USE_BACKUP=1
USE_SERVICE=1
USE_HEALTH=1
USE_VENV=1
DRY_RUN=0
MODE="deploy"
SWITCH_TO=""
# The cache of the page's build: the next update does not convert the same packs again.
export MEDIA_BUILD_CACHE="${MEDIA_BUILD_CACHE:-/var/cache/tryhackx-media-server/build}"
# A file in the folder of a release that never worked: interrupted or refused.
UNPROVEN=".unproven"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

case "${MEDIA_SERVER_LANGUAGE:-${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}}" in
    pl|pl_*) export MEDIA_SERVER_LANGUAGE="pl" ;;
    *) export MEDIA_SERVER_LANGUAGE="en" ;;
esac

say() { if [[ "$MEDIA_SERVER_LANGUAGE" == "pl" ]]; then printf '%s\n' "$1"; else printf '%s\n' "${2-$1}"; fi; }
die() { printf '%s: ' "$(say 'Błąd' 'Error')" >&2; say "$@" >&2; exit 1; }
note() { say "$@"; }
step() { printf '\n== '; say "$@"; }

run() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        printf '  (dry-run) %s\n' "$*"
        return 0
    fi
    "$@"
}

is_root() { [[ "${EUID:-$(id -u)}" -eq 0 ]]; }

usage() {
    if [[ "$MEDIA_SERVER_LANGUAGE" != "pl" ]]; then
        cat <<'USAGE'
Usage: release-debian.sh [OPTIONS]

  --source FOLDER      the program to release (this repository's folder unless given)
  --prefix FOLDER      the folder of releases (/opt/tryhackx-media-server unless given)
  --config FILE        the private configuration of the service
  --state-dir FOLDER   what stays between releases: the cache and the statistics (linked in as runtime/)
  --log-dir FOLDER     the logs (linked in as logs/)
  --service NAME       the systemd unit to restart
  --user / --group     the account of the service (www-data unless given)
  --build-frontend     run npm ci and the production build in the new release
  --migrate            copy the database and apply the migrations before the switch
  --migrate-config F   the configuration with an account that may change tables (--config unless given)
  --backup-dir FOLDER  where the copy of the database goes (unless given
                       /var/backups/tryhackx-media-server/database, the five newest)
  --no-backup          migrations without a copy of the database, because somebody else made one
  --keep N             how many releases stay on the disk (3 unless given, at least 2:
                       current and previous are counted in)
  --health-url URL     the address that says whether the release works (from the port in the configuration unless given)
  --timeout SECONDS    how long to wait for health/ready after the restart (60 unless given)
  --no-service         leave systemd alone (a first installation, before the unit is there)
  --no-health          do not check whether the release answers
  --no-venv            skip the installer; the release must already hold its own .venv
                       (a folder prepared elsewhere). The script checks that.
  --switch RELEASE     switch `current` to the named release from releases/
  --rollback           switch `current` to the release that `previous` points at
  --list               list the releases and end
  --dry-run            print the steps, change nothing
  -h, --help           this help
USAGE
        return
    fi
    cat <<'USAGE'
Użycie: release-debian.sh [OPCJE]

  --source KATALOG     drzewo do wydania (domyślnie katalog tego repozytorium)
  --prefix KATALOG     katalog wydań (domyślnie /opt/tryhackx-media-server)
  --config PLIK        prywatna konfiguracja usługi
  --state-dir KATALOG  trwały stan: cache i statystyki (dowiązany jako runtime/)
  --log-dir KATALOG    logi (dowiązane jako logs/)
  --service NAZWA      jednostka systemd do restartu
  --user / --group     konto usługi (domyślnie www-data)
  --build-frontend     wykonaj npm ci i produkcyjny build w nowym wydaniu
  --migrate            zrób kopię bazy i zastosuj migracje przed przełączeniem
  --migrate-config F   konfiguracja z kontem uprawnionym do DDL (domyślnie --config)
  --backup-dir KATALOG gdzie kłaść kopię bazy (domyślnie
                       /var/backups/tryhackx-media-server/database, pięć najnowszych)
  --no-backup          migracje bez kopii bazy, bo zrobił ją ktoś inny
  --keep N             ile wydań ma zostać na dysku (domyślnie 3, minimum 2 —
                       current i previous liczą się do tej liczby)
  --health-url URL     adres smoke testu (domyślnie z portu w konfiguracji)
  --timeout SEKUNDY    ile czekać na health/ready po restarcie (domyślnie 60)
  --no-service         nie dotykaj systemd (pierwsza instalacja, zanim jest jednostka)
  --no-health          pomiń smoke test
  --no-venv            pomiń instalator; wydanie musi już zawierać własne .venv
                       (drzewo przygotowane gdzie indziej). Skrypt to sprawdza.
  --switch WYDANIE     przełącz `current` na wskazane wydanie z releases/
  --rollback           przełącz `current` na wydanie wskazywane przez `previous`
  --list               wypisz wydania i zakończ
  --dry-run            wypisz kroki, nie zmieniaj niczego
  -h, --help           ta pomoc
USAGE
}

require_value() {
    [[ $# -ge 2 && -n "${2:-}" ]] || die "Opcja $1 wymaga wartości" "The option $1 needs a value"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --source) require_value "$@"; SOURCE="$2"; shift 2 ;;
        --prefix) require_value "$@"; PREFIX="$2"; shift 2 ;;
        --config) require_value "$@"; CONFIG="$2"; shift 2 ;;
        --migrate-config) require_value "$@"; MIGRATE_CONFIG="$2"; shift 2 ;;
        --state-dir) require_value "$@"; STATE_DIR="$2"; shift 2 ;;
        --log-dir) require_value "$@"; LOG_DIR="$2"; shift 2 ;;
        --backup-dir) require_value "$@"; BACKUP_DIR="$2"; shift 2 ;;
        --service) require_value "$@"; SERVICE="$2"; shift 2 ;;
        --user) require_value "$@"; SERVICE_USER="$2"; shift 2 ;;
        --group) require_value "$@"; SERVICE_GROUP="$2"; shift 2 ;;
        --keep) require_value "$@"; KEEP="$2"; shift 2 ;;
        --health-url) require_value "$@"; HEALTH_URL="$2"; shift 2 ;;
        --timeout) require_value "$@"; HEALTH_TIMEOUT="$2"; shift 2 ;;
        --switch) require_value "$@"; MODE="switch"; SWITCH_TO="$2"; shift 2 ;;
        --build-frontend) BUILD_FRONTEND=1; shift ;;
        --migrate) DO_MIGRATE=1; shift ;;
        --no-backup) USE_BACKUP=0; shift ;;
        --no-service) USE_SERVICE=0; shift ;;
        --no-health) USE_HEALTH=0; shift ;;
        --no-venv) USE_VENV=0; shift ;;
        --rollback) MODE="rollback"; shift ;;
        --list) MODE="list"; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "Nieznana opcja: $1" "Unknown option: $1" ;;
    esac
done

[[ "$KEEP" =~ ^[0-9]+$ ]] || die "--keep musi być liczbą" "--keep must be a number"
[[ "$HEALTH_TIMEOUT" =~ ^[0-9]+$ ]] || die "--timeout musi być liczbą sekund" "--timeout must be a number of seconds"
# Decimal on purpose: in [[ ]] and (( )) a leading zero means octal.
KEEP=$((10#$KEEP))
HEALTH_TIMEOUT=$((10#$HEALTH_TIMEOUT))
# Pruning never takes the release that --rollback goes back to.
[[ "$KEEP" -ge 2 ]] || die "--keep musi wynosić co najmniej 2 (current i previous)" "--keep must be at least 2 (current and previous)"

# Without a restart the old process still holds the port and would answer for the new release.
if [[ "$USE_SERVICE" -ne 1 && -z "$HEALTH_URL" ]]; then
    USE_HEALTH=0
fi
[[ -n "$MIGRATE_CONFIG" ]] || MIGRATE_CONFIG="$CONFIG"
[[ -n "$SOURCE" ]] || SOURCE="$(cd -- "$SCRIPT_DIR/.." && pwd)"

absolute() {
    # Targets of links have to be absolute, or `current` depends on where the script was started.
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *) printf '%s/%s\n' "$PWD" "$1" ;;
    esac
}

PREFIX="$(absolute "$PREFIX")"
STATE_DIR="$(absolute "$STATE_DIR")"
LOG_DIR="$(absolute "$LOG_DIR")"
BACKUP_DIR="$(absolute "$BACKUP_DIR")"

RELEASES="$PREFIX/releases"
CURRENT_LINK="$PREFIX/current"
PREVIOUS_LINK="$PREFIX/previous"
# Only this script names releases, and only names of this shape may be deleted.
RELEASE_NAME_RE='^[0-9]{8}-[0-9]{6}(-[0-9]{2,})?$'

link_target() {
    # The target as written, not realpath: the folder of the release, not where links inside it lead.
    if [[ -L "$1" ]]; then
        readlink "$1"
    fi
}

link_name() {
    # Compared by name: one path can be written in two ways, and a protected folder would then go under `rm -rf`.
    local target
    target="$(link_target "$1")"
    if [[ -n "$target" ]]; then
        basename -- "$target"
    fi
    return 0
}

make_dir() {
    # -o and -g need root; on one's own account the right mode is enough.
    local mode="$1" path="$2"
    if is_root; then
        run install -d -m "$mode" -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$path"
    else
        run install -d -m "$mode" "$path"
    fi
}

list_releases() {
    local current previous path name mark
    current="$(link_name "$CURRENT_LINK")"
    previous="$(link_name "$PREVIOUS_LINK")"
    if [[ ! -d "$RELEASES" ]]; then
        note "Brak wydań w $RELEASES" "There are no releases in $RELEASES"
        return 0
    fi
    for path in "$RELEASES"/*; do
        [[ -d "$path" ]] || continue
        name="$(basename -- "$path")"
        mark=""
        if [[ "$name" == "$current" ]]; then
            mark="  <- current"
        fi
        if [[ "$name" == "$previous" ]]; then
            mark="$mark  <- previous"
        fi
        printf '%s%s\n' "$name" "$mark"
    done
    return 0
}

atomic_link() {
    # rename(2) on a link is atomic: a reader sees the old release or the new one, never a gap.
    local target="$1" link="$2" temporary
    # rename(2) does not replace a folder with a link, and `mv` would leave a temporary file behind.
    if [[ -d "$link" && ! -L "$link" ]]; then
        die "$link jest katalogiem, a ma być dowiązaniem — usuń go albo przenieś, zanim uruchomisz wydanie" \
            "$link is a folder and should be a link. Remove it or move it before you make a release"
    fi
    temporary="$(dirname -- "$link")/.$(basename -- "$link").$$"
    # One run can use the same name twice, and `ln` would refuse to overwrite what an interrupted try left.
    run rm -f -- "$temporary" || return 1
    run ln -s -- "$target" "$temporary" || return 1
    run mv -Tf -- "$temporary" "$link" || return 1
}

service_action() {
    local action="$1"
    if [[ "$USE_SERVICE" -ne 1 ]]; then
        note "  pominięto systemctl $action $SERVICE (--no-service)" "  skipped: systemctl $action $SERVICE (--no-service)"
        return 0
    fi
    run systemctl "$action" "$SERVICE"
}

resolve_health_url() {
    local python="$1" port=""
    if [[ "$USE_HEALTH" -ne 1 || -n "$HEALTH_URL" ]]; then
        return 0
    fi
    # The port from the configuration the service will read; without an environment the interpreter from PATH reads it.
    if [[ ! -x "$python" ]]; then
        python="$(command -v python3 || true)"
    fi
    if [[ -n "$python" && -x "$python" ]]; then
        port="$("$python" - "$CONFIG" <<'PY' 2>/dev/null || true
import sys, tomllib
from pathlib import Path

try:
    raw = tomllib.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    port = int(raw.get("server", {}).get("port", 8765))
except Exception:
    port = 8765
print(port if 1 <= port <= 65535 else 8765)
PY
)"
    fi
    [[ "$port" =~ ^[0-9]+$ ]] || port=8765
    HEALTH_URL="http://127.0.0.1:$port/health/ready"
    return 0
}

missing_roots() {
    # Sources whose folder is missing now (an unplugged disk): the service answers 503 for them before the release too.
    python3 - "$CONFIG" <<'PY' 2>/dev/null || true
import sys, tomllib
from pathlib import Path

roots = tomllib.loads(Path(sys.argv[1]).read_text(encoding="utf-8")).get("roots", {})
print(" ".join(root_id for root_id, root in roots.items() if not Path(root["path"]).is_dir()))
PY
}

only_missing_roots() {
    # only_missing_roots ANSWER: does the service miss nothing but folders that do not exist? One it may not read still stops the release.
    local unavailable missing root
    unavailable="$(sed -n 's/.*"unavailable_roots":\[\([^]]*\)\].*/\1/p' <<< "$1" | tr -d '" ' | tr ',' ' ')"
    [[ -n "$unavailable" ]] || return 1
    missing=" $(missing_roots) "
    for root in $unavailable; do
        [[ "$missing" == *" $root "* ]] || return 1
    done
    note "  bez folderów, których teraz nie ma: $unavailable" "  without the folders that are not there now: $unavailable"
    return 0
}

wait_for_health() {
    if [[ "$USE_HEALTH" -ne 1 ]]; then
        if [[ "$USE_SERVICE" -ne 1 ]]; then
            note "  smoke test pominięty: bez restartu usługi odpowiedziałby stary proces" \
                "  whether the release answers was not checked: without a restart of the service the old process would answer"
        else
            note "  pominięto smoke test (--no-health)" "  whether the release answers was not checked (--no-health)"
        fi
        return 0
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        note "  (dry-run) czekanie na $HEALTH_URL" "  (dry-run) waiting for $HEALTH_URL"
        return 0
    fi
    # A clock, not a count of turns: a turn takes up to six seconds, and the last one gets only the time that is left.
    local started deadline attempt
    started=$SECONDS
    deadline=$((started + HEALTH_TIMEOUT))
    while true; do
        attempt=$((deadline - SECONDS))
        if [[ "$attempt" -gt 5 || "$attempt" -lt 1 ]]; then
            attempt=5
        fi
        if curl --fail --silent --max-time "$attempt" "$HEALTH_URL" >/dev/null 2>&1 \
           || only_missing_roots "$(curl --silent --max-time "$attempt" "$HEALTH_URL" 2>/dev/null || true)"; then
            note "  $HEALTH_URL odpowiada po $((SECONDS - started))s" "  $HEALTH_URL answers after $((SECONDS - started))s"
            return 0
        fi
        [[ "$SECONDS" -lt "$deadline" ]] || return 1
        sleep 1
    done
}

activate() {
    # Moves `current`, restarts and waits for health/ready. The caller decides where to go back when the release does not answer.
    local target="$1"
    atomic_link "$target" "$CURRENT_LINK" || return 1
    service_action restart || return 1
    wait_for_health || return 1
    return 0
}

prune_releases() {
    local current previous path name kept=0
    [[ -d "$RELEASES" ]] || return 0
    current="$(link_name "$CURRENT_LINK")"
    previous="$(link_name "$PREVIOUS_LINK")"
    # --keep counts `current` and `previous`, which are never deleted. A refused or interrupted release goes at the next successful one.
    if [[ -n "$current" && -d "$RELEASES/$current" ]]; then
        kept=$((kept + 1))
    fi
    if [[ -n "$previous" && -d "$RELEASES/$previous" && "$previous" != "$current" ]]; then
        kept=$((kept + 1))
    fi
    while IFS= read -r path; do
        [[ -n "$path" ]] || continue
        name="$(basename -- "$path")"
        if [[ "$name" == "$current" || "$name" == "$previous" ]]; then
            continue
        fi
        if [[ ! "$name" =~ $RELEASE_NAME_RE ]]; then
            note "  pominięto obcy katalog: $name" "  left alone, not a release: $name"
            continue
        fi
        if [[ -e "$path/$UNPROVEN" ]]; then
            note "  usuwanie wydania, które nie zadziałało: $name" "  removing a release that never worked: $name"
            run rm -rf -- "$path"
            continue
        fi
        if [[ "$kept" -lt "$KEEP" ]]; then
            kept=$((kept + 1))
            continue
        fi
        note "  usuwanie starego wydania: $name" "  removing an old release: $name"
        run rm -rf -- "$path"
    done < <(find "$RELEASES" -mindepth 1 -maxdepth 1 -type d | sort -r)
    return 0
}

if [[ "$MODE" == "list" ]]; then
    list_releases
    exit 0
fi

if [[ "$USE_SERVICE" -eq 1 && "$DRY_RUN" -eq 0 ]] && ! is_root; then
    die "Restart usługi wymaga roota — uruchom przez sudo albo dodaj --no-service" \
        "Restarting the service needs root. Run this with sudo or add --no-service"
fi

if [[ "$MODE" == "rollback" || "$MODE" == "switch" ]]; then
    # One spelling of the path, `$RELEASES/name`: a link written otherwise would not match when cleaning.
    if [[ "$MODE" == "rollback" ]]; then
        name="$(link_name "$PREVIOUS_LINK")"
        [[ -n "$name" ]] || die "Brak dowiązania $PREVIOUS_LINK — nie ma dokąd wracać" \
            "There is no link $PREVIOUS_LINK, so there is nothing to go back to"
    else
        name="$(basename -- "$SWITCH_TO")"
    fi
    target="$RELEASES/$name"
    [[ -d "$target" ]] || die "Wydanie nie istnieje: $target" "There is no such release: $target"
    if [[ "$USE_HEALTH" -eq 1 && "$DRY_RUN" -eq 0 ]]; then
        command -v curl >/dev/null 2>&1 || die "Do smoke testu potrzebny jest curl (albo --no-health)" \
            "Checking whether the release answers needs curl (or --no-health)"
    fi
    previous_name="$(link_name "$CURRENT_LINK")"
    previous=""
    if [[ -n "$previous_name" ]]; then
        previous="$RELEASES/$previous_name"
    fi
    [[ "$target" != "$previous" ]] || die "To wydanie jest już aktywne: $target" "This release is active already: $target"

    step "Przełączenie na $(basename -- "$target")" "Switching to $(basename -- "$target")"
    resolve_health_url "$target/.venv/bin/python"
    if [[ -n "$previous" ]]; then
        atomic_link "$previous" "$PREVIOUS_LINK"
    fi
    if ! activate "$target"; then
        die "Wydanie $(basename -- "$target") nie odpowiada; \`current\` wskazuje na nie — sprawdź journalctl -u $SERVICE" \
            "The release $(basename -- "$target") does not answer, and \`current\` points at it. Check: journalctl -u $SERVICE"
    fi
    run rm -f -- "$target/$UNPROVEN"
    note "Gotowe: current -> $(basename -- "$target")" "Done: current -> $(basename -- "$target")"
    exit 0
fi

# ---------------------------------------------------------------- nowe wydanie
[[ -f "$SOURCE/pyproject.toml" && -d "$SOURCE/src/media_server" ]] \
    || die "To nie wygląda na drzewo projektu: $SOURCE" "This does not look like the folder of the project: $SOURCE"
[[ -f "$CONFIG" ]] || die "Brak prywatnej konfiguracji: $CONFIG (utwórz ją instalatorem, docs/INSTALL-DEBIAN.md)" \
    "There is no private configuration: $CONFIG (make it with the installer, docs/INSTALL-DEBIAN.md)"
if [[ "$DO_MIGRATE" -eq 1 && ! -r "$MIGRATE_CONFIG" ]]; then
    die "Nie można odczytać konfiguracji do migracji: $MIGRATE_CONFIG" "The configuration for migrations cannot be read: $MIGRATE_CONFIG"
fi
command -v python3 >/dev/null 2>&1 || die "Brak python3" "python3 is missing"
command -v tar >/dev/null 2>&1 || die "Brak tar" "tar is missing"
# A missing tool stops the release here, and not in `activate`, when `current` already points at the new one.
if [[ "$USE_HEALTH" -eq 1 && "$DRY_RUN" -eq 0 ]]; then
    command -v curl >/dev/null 2>&1 || die "Do smoke testu potrzebny jest curl (albo --no-health)" \
            "Checking whether the release answers needs curl (or --no-health)"
fi

# Names have to grow with time, because cleaning goes by them: the suffix follows the highest there is, padded with zeros.
stamp="$(date -u +%Y%m%d-%H%M%S)"
release="$RELEASES/$stamp"
highest=0
if [[ -d "$RELEASES" ]]; then
    while IFS= read -r sibling; do
        [[ -n "$sibling" ]] || continue
        candidate="${sibling##*-}"
        if [[ "$candidate" =~ ^[0-9]+$ ]] && ((10#$candidate > highest)); then
            highest=$((10#$candidate))
        fi
    done < <(find "$RELEASES" -mindepth 1 -maxdepth 1 -name "${stamp}-*" 2>/dev/null)
fi
if [[ -e "$release" || "$highest" -gt 0 ]]; then
    release="$RELEASES/$stamp-$(printf '%02d' "$((highest + 1))")"
fi

step "Nowe wydanie: $release" "New release: $release"
note "  źródło: $SOURCE" "  from: $SOURCE"
run install -d -m 0755 "$RELEASES"
make_dir 0750 "$STATE_DIR"
make_dir 0750 "$STATE_DIR/thumbnails"
make_dir 0750 "$LOG_DIR"
run install -d -m 0750 "$release"

step "Kopiowanie drzewa" "Copying the program"
# No .git, no environments and no private files; the state comes in through the links below.
copy_excludes=(
    --exclude=./.git
    --exclude=./.venv
    --exclude=./runtime
    --exclude=./logs
    --exclude=./backups
    --exclude=./frontend/node_modules
    --exclude=./frontend/.cache
    --exclude=./public/assets/build.next
    --exclude=./public/assets/build.old
    --exclude=./config/config.local.toml
    --exclude=./integrations/php/stage/config.local.php
    --exclude='*.pyc'
    --exclude=__pycache__
    --exclude=.pytest_cache
    --exclude=.ruff_cache
)
if [[ "$BUILD_FRONTEND" -eq 0 ]]; then
    # The page comes ready in public/assets/build; its sources are needed only for building.
    copy_excludes+=(--exclude=./frontend)
fi
if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '  (dry-run) tar %s -> %s\n' "$SOURCE" "$release"
else
    tar -c -C "$SOURCE" "${copy_excludes[@]}" \
        . | tar -x --no-overwrite-dir -C "$release"
        # --no-overwrite-dir: the archive's `./` would bring the mode and the owner of the source folder.
    # The installer of an older version had another name; it stays where this version was unpacked over it.
    for former in "$release"/*.sh; do
        if [[ "${former##*/}" != "install-debian.sh" ]] && grep -qs 'installer/debian/lib' -- "$former"; then rm -f -- "$former"; fi
    done
    : > "$release/$UNPROVEN"
fi

if [[ "$USE_VENV" -eq 1 ]]; then
    step "Środowisko Pythona z requirements.lock" "The Python environment from requirements.lock"
    install_args=(--config "$CONFIG")
    if [[ "$BUILD_FRONTEND" -eq 1 ]]; then
        install_args+=(--build-frontend)
    fi
    run python3 "$release/scripts/install.py" "${install_args[@]}"
    if [[ "$BUILD_FRONTEND" -eq 1 ]]; then
        # The page is built; npm's packages and frontend/vendor would weigh gigabytes in every release that is kept.
        for family in milkdrop-presets avs-presets shader-visualizers; do
            skipped="$MEDIA_BUILD_CACHE/$family/failed.txt"
            if [[ -s "$skipped" ]]; then
                note "  pominięte pliki z paczki $family: $(wc -l < "$skipped"), całość w $skipped" \
                    "  files of the pack $family left out: $(wc -l < "$skipped"), all of them in $skipped"
                head -n 20 -- "$skipped" | sed 's/^/    /'
            fi
        done
        step "Sprzątanie po budowaniu interfejsu" "Cleaning up after building the interface"
        run rm -rf -- "$release/frontend/node_modules" "$release/frontend/vendor"
    fi
elif [[ "$BUILD_FRONTEND" -eq 1 ]]; then
    die "--build-frontend wymaga instalatora; nie łącz go z --no-venv" "--build-frontend needs the installer; do not use it with --no-venv"
fi

# The unit names current/.venv/bin/python, so a release without it may not become `current`; --no-venv is for whoever puts it there.
if [[ "$DRY_RUN" -eq 0 && ! -x "$release/.venv/bin/python" ]]; then
    if [[ "$USE_SERVICE" -eq 1 ]]; then
        die "Wydanie nie ma $release/.venv/bin/python, a jednostka $SERVICE właśnie tego pliku szuka — nie przełączam na nie \`current\`" \
            "The release has no $release/.venv/bin/python, and the unit $SERVICE starts just that file, so \`current\` stays where it was"
    fi
    note "  UWAGA: wydanie nie ma .venv/bin/python; z --no-service nikt go teraz nie uruchomi," \
        "  NOTE: the release has no .venv/bin/python; with --no-service nobody starts it now,"
    note "         ale jednostka systemd na takim wydaniu nie wstanie" "        but the systemd unit will not start on such a release"
fi

step "Prawa dostępu" "Permissions"
# The service and PHP read the code and may not write in it; they write only to the linked state.
run chmod -R u=rwX,g=rX,o= "$release"
if is_root; then
    run chown -R "root:$SERVICE_GROUP" "$release"
    if command -v sudo >/dev/null 2>&1 && [[ "$DRY_RUN" -eq 0 ]] \
       && ! sudo -n -u "$SERVICE_USER" test -r "$CONFIG" 2>/dev/null; then
        note "  UWAGA: $SERVICE_USER może nie mieć prawa odczytu $CONFIG" "  NOTE: $SERVICE_USER may not be allowed to read $CONFIG"
        note "         (oczekiwane: chown root:$SERVICE_GROUP i chmod 0640)" "        (expected: chown root:$SERVICE_GROUP and chmod 0640)"
    fi
fi

step "Dowiązania do trwałego stanu" "Links to what stays between releases"
note "  $release/runtime -> $STATE_DIR"
note "  $release/logs    -> $LOG_DIR"
run ln -sfn -- "$STATE_DIR" "$release/runtime"
run ln -sfn -- "$LOG_DIR" "$release/logs"

if [[ "$DO_MIGRATE" -eq 1 && "$USE_BACKUP" -eq 1 ]]; then
    step "Kopia bazy" "Copy of the database"
    run "$release/.venv/bin/python" "$release/scripts/secret-backup.py" database \
        --config "$MIGRATE_CONFIG" --output-dir "$BACKUP_DIR" \
        || die "Kopia bazy się nie udała. Baza i działające wydanie są bez zmian; popraw przyczynę albo zrób kopię sam i dodaj --no-backup" \
            "The copy of the database failed. The database and the running release are unchanged. Remove the cause, or make a copy yourself and add --no-backup"
fi

if [[ "$DO_MIGRATE" -eq 1 ]]; then
    step "Migracje" "Migrations"
    note "  konfiguracja: $MIGRATE_CONFIG" "  configuration: $MIGRATE_CONFIG"
    run "$release/.venv/bin/python" -m media_server --config "$MIGRATE_CONFIG" migrate
fi

previous_name="$(link_name "$CURRENT_LINK")"
previous=""
if [[ -n "$previous_name" ]]; then
    previous="$RELEASES/$previous_name"
fi
resolve_health_url "$release/.venv/bin/python"

step "Przełączenie i smoke test" "Switching, and checking that the new release answers"
if [[ -n "$HEALTH_URL" ]]; then
    note "  health: $HEALTH_URL"
fi
if activate "$release"; then
    run rm -f -- "$release/$UNPROVEN"
    if [[ -n "$previous" ]]; then
        atomic_link "$previous" "$PREVIOUS_LINK"
    fi
else
    if [[ -n "$previous" ]]; then
        note "Nowe wydanie nie odpowiada — powrót do $(basename -- "$previous")" "The new release does not answer. Going back to $(basename -- "$previous")"
        atomic_link "$previous" "$CURRENT_LINK" || true
        service_action restart || true
        wait_for_health || note "UWAGA: poprzednie wydanie też nie odpowiada" "NOTE: the previous release does not answer either"
    else
        note "Nowe wydanie nie odpowiada, a nie ma poprzedniego, do którego można wrócić" \
            "The new release does not answer, and there is no previous one to go back to"
    fi
    die "Wydanie $(basename -- "$release") odrzucone; katalog zostaje do wglądu" \
        "The release $(basename -- "$release") was rejected; its folder stays so that you can look into it"
fi

step "Sprzątanie starych wydań (--keep $KEEP)" "Removing old releases (--keep $KEEP)"
prune_releases

step "Gotowe" "Done"
note "  current  -> $(link_target "$CURRENT_LINK")"
note "  previous -> $(link_target "$PREVIOUS_LINK")"
if [[ "$USE_SERVICE" -ne 1 ]]; then
    note "  UWAGA: usługa nie była restartowana (--no-service), więc ruch nadal" "  NOTE: the service was not restarted (--no-service), so the previous"
    note "         obsługuje poprzednie wydanie — zrestartuj ją sam:" "        release still answers. Restart it yourself:"
    note "         systemctl restart $SERVICE" "        systemctl restart $SERVICE"
fi
