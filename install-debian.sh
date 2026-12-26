#!/usr/bin/env bash
# TryHackX Media Server: the installer for Debian 13. What it can do: --help.
# It asks, runs the system's commands and reports; every decision belongs to the tested helper in Python (installer/setup_helper).
# No Polish letters here on purpose: the texts are in installer/debian/lang/*.sh.
set -euo pipefail

# `su` without the dash keeps the user's PATH, which on Debian has no /usr/sbin.
for THX_SBIN in /usr/local/sbin /usr/sbin /sbin; do
    case ":$PATH:" in *":$THX_SBIN:"*) ;; *) PATH="$PATH:$THX_SBIN" ;; esac
done
export PATH
unset THX_SBIN

THX_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if command -v cygpath >/dev/null 2>&1; then
    # Git Bash on Windows (where the dry run can be tried): a form Python understands too.
    THX_ROOT="$(cygpath -m -- "$THX_ROOT")"
fi
THX_INSTALLER="$THX_ROOT/installer"
SYS="${TRYHACKX_SYSROOT:-}"

MODE="install"
TOPIC=""
DRY_RUN=0
UNATTENDED=0
FORCE_PLAIN=0
ANSWERS_FILE=""
LANG_CODE=""
LANG_GIVEN=0
LOG_FILE=""
FLOW="install"
UI_MODE="plain"
PYTHON=""
DB_CLIENT=""
WORK_DIR=""
REQUEST=""
QUIET_EXIT=0
STEP_INDEX=0
STEP_COUNT=0
WARNINGS=()
declare -A MSG=() A=() E=() P=() R=() ST=()

option_value() {
    if [[ $# -lt 2 || -z "${2:-}" ]]; then
        printf 'Opcja %s wymaga wartosci / option %s needs a value\n' "$1" "$1" >&2
        exit 2
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        # The Polish spellings are those of the notes people have from before 1.7.0.
        --lang|--jezyk) option_value "$@"; LANG_CODE="$2"; LANG_GIVEN=1; shift 2 ;;
        --dry-run|--na-probe) DRY_RUN=1; shift ;;
        --answers|--odpowiedzi) option_value "$@"; ANSWERS_FILE="$2"; UNATTENDED=1; shift 2 ;;
        --reconfigure|--zmien)
            MODE="change"
            shift
            if [[ $# -gt 0 && "$1" != -* ]]; then TOPIC="$1"; shift; fi ;;
        --rotate|--odnow) MODE="rotate"; shift ;;
        --uninstall|--odinstaluj) MODE="uninstall"; shift ;;
        --status) MODE="status"; shift ;;
        --plain|--bez-okien) FORCE_PLAIN=1; shift ;;
        --log) option_value "$@"; LOG_FILE="$2"; shift 2 ;;
        -h|--help|--pomoc) MODE="help"; shift ;;
        *)
            printf 'Nieznana opcja / unknown option: %s (--help)\n' "$1" >&2
            exit 2 ;;
    esac
done

case "$TOPIC" in
    "") ;;
    folders|foldery) TOPIC="folders" ;;
    access|dostep) TOPIC="access" ;;
    admin) TOPIC="admin" ;;
    update|aktualizacja) TOPIC="update" ;;
    migrate|migracje) TOPIC="migrate" ;;
    vps) TOPIC="vps" ;;
    *)
        printf 'Nie wiem, co zmienic / unknown topic: %s (folders, access, admin, update, migrate, vps)\n' "$TOPIC" >&2
        exit 2 ;;
esac
case "$LANG_CODE" in
    ""|pl|en) ;;
    *)
        printf 'Jezyk / language: pl, en\n' >&2
        exit 2 ;;
esac

for library in common ui detect wizard plan \
        steps-system steps-config steps-database steps-apache steps-firewall steps-vps steps-finish \
        flow-install flow-change flow-rotate flow-uninstall; do
    if [[ ! -r "$THX_INSTALLER/debian/lib/$library.sh" ]]; then
        printf 'Nie znaleziono %s. Rozpakuj cala paczke i uruchom skrypt z jej katalogu.\n' "installer/debian/lib/$library.sh" >&2
        printf '%s was not found. Unpack the whole package and run the script from its folder.\n' "installer/debian/lib/$library.sh" >&2
        exit 1
    fi
    # shellcheck source=/dev/null
    source "$THX_INSTALLER/debian/lib/$library.sh"
done

INSTALL_PY="${TRYHACKX_INSTALL_PY:-$THX_ROOT/scripts/install.py}"
RELEASE_SCRIPT="${TRYHACKX_RELEASE_SCRIPT:-$THX_ROOT/scripts/release-debian.sh}"

load_language() {
    # shellcheck source=/dev/null
    source "$THX_INSTALLER/debian/lang/$LANG_CODE.sh"
    # Every program the installer starts answers in it too.
    export MEDIA_SERVER_LANGUAGE="$LANG_CODE"
}

system_language() {
    # Polish on a Polish system, English on any other.
    case "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" in
        pl|pl_*) printf 'pl' ;;
        *) printf 'en' ;;
    esac
}

ensure_utf8() {
    # The sentences are UTF-8; a machine installed with the "C" locale would draw them as garbage.
    local charmap
    charmap="$(locale charmap 2>/dev/null || true)"
    if [[ "$charmap" != "UTF-8" ]]; then
        export LC_ALL=C.UTF-8 LANG=C.UTF-8
    fi
    return 0
}

find_python() {
    # Every decision of this installer is made by its Python helper, so Python comes first.
    PYTHON="${TRYHACKX_PYTHON:-}"
    if [[ -z "$PYTHON" ]]; then
        if have python3; then PYTHON="python3"; elif have python; then PYTHON="python"; fi
    fi
    if [[ -n "$PYTHON" ]]; then return 0; fi
    if [[ "$DRY_RUN" -eq 1 || "${EUID:-$(id -u)}" -ne 0 ]]; then
        die_t error.noPython
    fi
    say bootstrap.python
    run env DEBIAN_FRONTEND=noninteractive apt-get update || die_t error.apt.update
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 || die_t error.apt.install
    PYTHON="python3"
    return 0
}

dispatch() {
    # dispatch FLOW - one of the named flows.
    case "$1" in
        install) flow_install ;;
        folders) flow_folders ;;
        access) flow_access ;;
        admin) flow_admin ;;
        update) flow_update ;;
        migrate) flow_migrate ;;
        vps) flow_vps ;;
        rotate) flow_rotate ;;
        uninstall) flow_uninstall ;;
        *) die_t error.flow "$1" ;;
    esac
}

main() {
    local flow
    if [[ -z "$LANG_CODE" ]]; then LANG_CODE="$(system_language)"; fi
    ensure_utf8
    load_language
    if [[ "$MODE" == "help" ]]; then
        t help.text
        printf '\n'
        return 0
    fi
    trap on_exit EXIT
    # Without these a dropped SSH connection ends bash with the code of the last command, 0, and on_exit takes a broken off change for a finished one.
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    start_work
    # --status only reads: no log left in /var/log for it, and no lock -
    # it may be asked while an installation runs.
    if [[ "$MODE" != "status" ]]; then start_log; fi
    find_python

    if [[ "$UNATTENDED" -eq 1 ]]; then
        [[ -r "$ANSWERS_FILE" ]] || die_t error.answers.missing "$ANSWERS_FILE"
        load_answers_file
    fi
    ui_init

    emit "TryHackX Media Server - $(t banner.title "$(sed -n 's/^version = "\(.*\)".*/\1/p' "$THX_ROOT/pyproject.toml" 2>/dev/null | head -n 1)")"
    if [[ "$DRY_RUN" -eq 1 ]]; then say banner.dry; fi
    if [[ -n "$LOG_FILE" ]]; then say banner.log "$LOG_FILE"; fi

    detect_machine
    if [[ "$MODE" != "status" ]]; then take_lock; fi
    load_state
    # A dry run needs no root - but without it an installation that is here cannot be seen.
    if [[ "${E[unreadable]:-0}" -eq 1 && "$MODE" != "status" ]]; then warn status.needRoot "$CONFIG_DIR"; fi

    case "$MODE" in
        status)
            show_status ;;
        uninstall)
            dispatch uninstall ;;
        rotate)
            dispatch rotate ;;
        change)
            if [[ "${E[existing]}" -ne 1 ]]; then stop_t error.notInstalled "$CONFIG"; fi
            flow="$TOPIC"
            if [[ -z "$flow" && "$UNATTENDED" -eq 1 ]]; then flow="${A[flow]:-}"; fi
            if [[ "$flow" == "install" ]]; then stop_t error.alreadyInstalled "$CONFIG"; fi
            if installation_unfinished; then
                # Nothing after the step that stopped was done: no timers, no catalogue. A change alone would hide that.
                if [[ "$UNATTENDED" -eq 1 ]]; then stop_t error.unfinished; fi
                say install.finishFirst
                flow="install"
            fi
            if [[ -n "$flow" ]]; then dispatch "$flow"; else flow_maintain; fi ;;
        install)
            if [[ "$UNATTENDED" -eq 1 ]]; then
                dispatch "${A[flow]:-install}"
            elif [[ "${E[existing]}" -eq 1 ]] && ! installation_unfinished; then
                flow_maintain
            else
                dispatch install
            fi ;;
    esac
    return 0
}

main
