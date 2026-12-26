# shellcheck shell=bash
# From the machine and the answers to a plan, shown before anything changes, and the end of every run.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

declare -A PROBLEMS=()
declare -A PLAN_WARNINGS=()
declare -A EXISTING_ROOTS=()
# Every library the catalogue knows, switched-off ones too, and where it was: the same folder gets its identifier back, and a new one never takes it over.
declare -A RECORDED=()
EXTRA_PROBLEMS=()
ADMIN_PASSWORD=""

load_state() {
    ST=()
    if [[ -f "$SYS$STATE_FILE" ]]; then
        req_new
        req state_file "$SYS$STATE_FILE"
        if helper debian-state-read && [[ "${R[found]:-0}" == "1" ]]; then
            take state ST
        fi
    fi
    return 0
}

copy_list() {
    # copy_list SOURCE-ARRAY SOURCE-PREFIX TARGET-ARRAY TARGET-PREFIX
    local -n _from="$1" _to="$3"
    local count position
    count="${_from[$2.count]:-0}"
    for ((position = 0; position < count; position++)); do
        _to[$4.$position]="${_from[$2.$position]}"
    done
    _to[$4.count]="$count"
    return 0
}

recorded_ports() {
    # The extra ports of a record from before it kept them: those among the rules that are not the site's own.
    local rule pattern='^allow ([0-9]+/(tcp|udp)) comment tryhackx-media$'
    while IFS= read -r rule; do
        if [[ "$rule" =~ $pattern && "${BASH_REMATCH[1]}" != "80/tcp" && "${BASH_REMATCH[1]}" != "443/tcp" ]]; then
            printf '%s\n' "${BASH_REMATCH[1]}"
        fi
    done < <(list_items ST firewall.rules)
    return 0
}

load_firewall_answers() {
    # What was decided about the firewall last time. "This computer only" is no decision: nothing was offered there.
    local was="${ST[access.mode]}" ports=()
    A[options.fail2ban]=1
    if [[ "$was" == "direct" ]]; then A[options.fail2ban]="${ST[fail2ban.installed]:-0}"; fi
    if [[ "$was" == "local" ]]; then return 0; fi
    A[firewall.manage]="${ST[firewall.manage]:-${ST[firewall.managed]:-1}}"
    if [[ -n "${ST[firewall.trust_lan]:-}" ]]; then
        A[firewall.trust_lan]="${ST[firewall.trust_lan]}"
        copy_list ST firewall.lan_subnets A firewall.lan_subnets
        copy_list ST firewall.extra_ports A firewall.extra_ports
        return 0
    fi
    # A record from before these were kept: read off the rules it left.
    if [[ "$was" != "direct" && "${ST[firewall.rules.count]:-0}" -gt 0 ]] \
        && ! list_items ST firewall.rules | grep -q '^allow from .* comment tryhackx-media-reach$'; then
        A[firewall.trust_lan]=0
    fi
    while IFS= read -r was; do ports+=("$was"); done < <(recorded_ports)
    set_list A firewall.extra_ports "${ports[@]}"
    return 0
}

offer_existing_folders() {
    # The folders of the configuration as the first answers, with what each of them holds.
    local count="${EXISTING_ROOTS[count]:-0}" position
    A[folders.count]="$count"
    for ((position = 0; position < count; position++)); do
        A[folders.$position.id]="${EXISTING_ROOTS[$position.id]}"
        A[folders.$position.path]="${EXISTING_ROOTS[$position.path]}"
        A[folders.$position.kind]="mixed"
    done
    load_kinds
}

load_installation() {
    # Fill the answers from the installation that is there. Reads only.
    [[ -f "$SYS$CONFIG" ]] || stop_t error.notInstalled "$CONFIG"
    answers_defaults
    req_new
    req config "$SYS$CONFIG"
    ask_helper debian-installed
    A[options.service_port]="${R[summary.server_port]:-8765}"
    A[database.name]="${R[summary.database.name]:-media_server}"
    A[database.user]="${R[summary.database.user]:-media_server}"
    take summary.roots EXISTING_ROOTS
    if [[ -n "${ST[access.mode]:-}" ]]; then
        # What the installer set last time.
        A[access.mode]="${ST[access.mode]}"
        A[access.host_name]="${ST[access.host_name]:-}"
        A[access.home_address]="${ST[access.home_address]:-}"
        A[access.allow_lan]="${ST[access.allow_lan]:-0}"
        case "${ST[access.certificate]:-}" in
            letsencrypt|selfsigned|files) A[access.certificate]="${ST[access.certificate]}" ;;
        esac
        A[access.acme_email]="${ST[access.acme_email]:-}"
        A[access.acme_agree_tos]="${ST[access.acme_agree_tos]:-0}"
        if [[ "${A[access.certificate]}" == "files" ]]; then
            A[access.certificate_file]="${ST[access.certificate_file]:-}"
            A[access.key_file]="${ST[access.key_file]:-}"
        fi
        copy_list ST access.vps_addresses A access.vps_addresses
        load_firewall_answers
    else
        # Set up by hand: what its configuration implies. Nothing is claimed until a change is made.
        A[access.mode]="${R[access.mode]:-local}"
        A[access.host_name]="${R[access.host_name]:-}"
        copy_list R access.vps_addresses A access.vps_addresses
    fi
    offer_existing_folders
    return 0
}

load_kinds() {
    # What each folder holds: from the catalogue when it answers, else a guess from the name, which the person confirms.
    local count="${A[folders.count]:-0}" position
    req_new
    if [[ -x "$SYS$VENV_PYTHON" || -z "$SYS" ]] && have runuser; then
        (cd "$SYS/" 2>/dev/null || cd /; runuser -u "$SERVICE_USER" -- "$VENV_PYTHON" -m media_server --config "$CONFIG" roots list) \
            > "$WORK_DIR/roots.json" 2>/dev/null || true
        if [[ -s "$WORK_DIR/roots.json" ]]; then req json_file "$WORK_DIR/roots.json"; fi
    fi
    req roots.count "$count"
    for ((position = 0; position < count; position++)); do
        req "roots.$position.id" "${A[folders.$position.id]}"
        req "roots.$position.path" "${A[folders.$position.path]}"
    done
    ask_helper debian-kinds
    for ((position = 0; position < count; position++)); do
        A[folders.$position.kind]="${R[roots.$position.kind]:-mixed}"
    done
    take recorded RECORDED
    rm -f "$WORK_DIR/roots.json"
    return 0
}

password_settled() {
    # 1 when no password source has to be named: a dry run, or the password is read already.
    if [[ "$DRY_RUN" -eq 1 || -n "${ADMIN_PASSWORD:-}" ]]; then printf '1'; else printf '0'; fi
}

asked_flow() {
    # The flow the command line names; empty when it leaves that to the answers file.
    case "$MODE" in
        change) printf '%s' "$TOPIC" ;;
        rotate|uninstall) printf '%s' "$MODE" ;;
    esac
}

read_answers_file() {
    req_new
    req path "$(native_path "$ANSWERS_FILE")"
    req flow "$(asked_flow)"
    req password_optional "$(password_settled)"
    ask_helper debian-answers
}

load_answers_file() {
    local position count
    read_answers_file
    take answers A
    take problems PROBLEMS
    # The file may name the language of the run; --lang on the command line wins.
    if [[ "$LANG_GIVEN" -eq 0 && "${A[language]:-}" =~ ^(pl|en)$ && "${A[language]}" != "$LANG_CODE" ]]; then
        LANG_CODE="${A[language]}"
        load_language
    fi
    count="${PROBLEMS[count]:-0}"
    if [[ "$count" -gt 0 ]]; then
        say answers.invalid "$ANSWERS_FILE"
        for ((position = 0; position < count; position++)); do
            fail label.plain "$(problem_text PROBLEMS "$position")"
        done
        QUIET_EXIT=1
        exit 2
    fi
    return 0
}

load_admin_password() {
    # Unattended: from a file only root reads, or from the environment. Never from the answers file.
    local file="${A[admin.password_file]:-}" mode
    ADMIN_PASSWORD=""
    if [[ -n "$file" ]]; then
        if [[ ! -r "$SYS$file" ]]; then
            EXTRA_PROBLEMS+=("$(t problem.password.unreadable "$file")")
            return 0
        fi
        mode="$(probe stat -c '%a' "$SYS$file")"
        if [[ -z "$SYS" && "$mode" =~ ^[0-7]+$ ]] && (((8#$mode & 8#077) != 0)); then
            EXTRA_PROBLEMS+=("$(t problem.password.open "$file" "$mode")")
            return 0
        fi
        IFS= read -r ADMIN_PASSWORD < "$SYS$file" || true
        ADMIN_PASSWORD="${ADMIN_PASSWORD%$'\r'}"
    elif [[ -n "${TRYHACKX_ADMIN_PASSWORD:-}" ]]; then
        ADMIN_PASSWORD="$TRYHACKX_ADMIN_PASSWORD"
        # Out of the environment at once: every program started from here on would inherit it.
        unset TRYHACKX_ADMIN_PASSWORD
    elif [[ "$DRY_RUN" -eq 1 ]]; then
        # A dry run creates no account: it does not need the password it would not use.
        return 0
    fi
    if [[ "$(password_length "$ADMIN_PASSWORD")" -lt 12 ]]; then
        EXTRA_PROBLEMS+=("$(t admin.error.short)")
        ADMIN_PASSWORD=""
        return 0
    fi
    add_secret "$ADMIN_PASSWORD"
    return 0
}

choose_service_port() {
    if [[ "${A[options.service_port]:-0}" =~ ^[0-9]+$ && "${A[options.service_port]:-0}" -ge 1024 ]]; then return 0; fi
    A[options.service_port]="$(free_service_port)"
    return 0
}

make_plan() {
    # The helper checks the answers once more and says what they mean on this machine.
    local interactive=1 line position count="${EXISTING_ROOTS[count]:-0}"
    if [[ "$UNATTENDED" -eq 1 ]]; then interactive=0; fi
    A[flow]="$FLOW"
    A[language]="$LANG_CODE"
    E[ufw_enabled_by_installer]="${ST[firewall.enabled_by_installer]:-0}"
    copy_list ST apache.disabled_sites E disabled_sites
    # Afterwards it comes from the configuration: the running service holds the port that would be tried first.
    if [[ "$FLOW" == "install" ]]; then choose_service_port; fi
    req_new
    req interactive "$interactive"
    req password_optional "$(password_settled)"
    req check_folders 1
    req sysroot "$SYS"
    req existing.count "$count"
    for ((position = 0; position < count; position++)); do req "existing.$position.path" "${EXISTING_ROOTS[$position.path]}"; done
    req_table answers A
    req_table env E
    ask_helper debian-plan
    take answers A
    take plan P
    take problems PROBLEMS
    take warnings PLAN_WARNINGS
    if [[ "$FLOW" != "install" && "$FLOW" != "access" ]]; then return 0; fi
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then EXTRA_PROBLEMS+=("$line"); fi
    done < <(port_problems "${A[access.mode]}")
    if [[ "$FLOW" == "install" ]]; then database_findings; fi
    return 0
}

add_warning() {
    # add_warning CODE [ARGUMENT...] - one more of the plan's warnings, in the form the helper gives them.
    local index="${PLAN_WARNINGS[count]:-0}" position=0
    PLAN_WARNINGS[$index.code]="$1"
    shift
    PLAN_WARNINGS[$index.args.count]=$#
    while [[ $# -gt 0 ]]; do PLAN_WARNINGS[$index.args.$position]="$1"; position=$((position + 1)); shift; done
    PLAN_WARNINGS[count]=$((index + 1))
}

database_findings() {
    # What is there already under the names of this installation, unless it made them itself before it stopped.
    local name="${A[database.name]}" user="${A[database.user]}" tables
    if [[ -z "$DB_CLIENT" || "${E[is_root]:-0}" != "1" ]]; then return 0; fi
    tables="$(db_count "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = '$name'")"
    if [[ "${tables:-0}" != "0" ]] && ! database_is_ours; then add_warning plan.db_existing "$name" "$tables"; fi
    if [[ "${ST[database.account_by_installer]:-0}" != "1" && "$(db_count "SELECT COUNT(*) FROM mysql.user WHERE User = '$user'")" =~ ^[1-9] ]]; then
        add_warning plan.db_account "$user"
    fi
    return 0
}

database_is_ours() {
    # Whether this installer created the database the configuration names: an uninstall takes only such a one.
    [[ "${ST[database.created_by_installer]:-0}" == "1" && "${ST[database.name]:-}" == "${A[database.name]:-}" ]]
}

report_problems() {
    # Everything that stands in the way, at once. Returns 1 when there is anything.
    local count="${PROBLEMS[count]:-0}" position text="" line
    for ((position = 0; position < count; position++)); do
        text="$text- $(problem_text PROBLEMS "$position")"$'\n'
    done
    for line in "${EXTRA_PROBLEMS[@]:-}"; do
        if [[ -n "$line" ]]; then text="$text- $line"$'\n'; fi
    done
    if [[ -z "$text" ]]; then return 0; fi
    emit ""
    say problems.title
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then emit "  [x]  ${line#- }"; fi
    done <<< "$text"
    if [[ "$UI_MODE" == "whiptail" ]]; then ui_msg "$(t problems.title)" "$text"; fi
    return 1
}

report_warnings() {
    local count="${PLAN_WARNINGS[count]:-0}" position
    for ((position = 0; position < count; position++)); do
        warn label.plain "$(problem_text PLAN_WARNINGS "$position")"
    done
    return 0
}

summary_lines() {
    # Every change the flow will make, one sentence per line.
    local mode="${A[access.mode]}" count position item
    case "$FLOW" in
        install|access)
            t summary.mode "$(t "mode.$mode")" "${P[letter]:-?}"
            printf '\n'
            while IFS= read -r item; do
                if [[ -n "$item" ]]; then t summary.address "$item"; printf '\n'; fi
            done < <(addresses_list)
            t summary.packages "$(list_items P packages | tr '\n' ' ')"
            printf '\n'
            if [[ -n "${P[php_fpm]:-}" ]]; then t summary.phpFpm "${P[php_fpm]}"; printf '\n'; fi
            t summary.modules "$(list_items P modules | tr '\n' ' ')"
            printf '\n' ;;
    esac
    if [[ "$FLOW" == "install" ]]; then
        t summary.database "${A[database.name]}" "${A[database.user]}" "${P[migrate_user]:-}"
        printf '\n'
        t summary.config "$CONFIG" "$MIGRATE_CONFIG"
        printf '\n'
        t summary.release "$PREFIX"
        printf '\n'
        t summary.units "${UNITS[*]}"
        printf '\n'
        t summary.admin "${A[admin.username]}"
        printf '\n'
    fi
    if [[ "$FLOW" == "install" || "$FLOW" == "folders" ]]; then
        count="${A[folders.count]:-0}"
        for ((position = 0; position < count; position++)); do
            t summary.folder "${A[folders.$position.path]}" "$(t "kind.${A[folders.$position.kind]}")" "${A[folders.$position.id]:-?}"
            printf '\n'
        done
        if [[ "$FLOW" == "folders" ]]; then t summary.folders.note; printf '\n'; fi
    fi
    case "$FLOW" in
        install|access)
            t summary.access "${P[config.base_url]:-/}" "${P[config.proxy_trusted]:--}" "$(yes_no "${P[config.require_https]:-1}")"
            printf '\n'
            case "${P[certificate.kind]:-none}" in
                origin) t summary.cert.origin "${P[certificate.file]}"; printf '\n' ;;
                letsencrypt) t summary.cert.le "${A[access.host_name]}"; printf '\n' ;;
                selfsigned) t summary.cert.self "${P[certificate.file]}"; printf '\n' ;;
                files) t summary.cert.files "${P[certificate.file]}"; printf '\n' ;;
            esac
            for item in $(list_items P sites); do
                t summary.site "$SITES_AVAILABLE/$item.conf"
                printf '\n'
            done
            for item in $(list_items P disable_sites); do
                if site_is_enabled "$item" || [[ "${E[apache_installed]:-0}" -ne 1 ]]; then t summary.site.off "$item"; printf '\n'; fi
            done
            if [[ "${P[firewall.manage]:-0}" == "1" ]]; then
                while IFS= read -r item; do
                    if [[ -n "$item" ]]; then t summary.firewall.rule "$item"; printf '\n'; fi
                done < <(list_items P firewall.rules)
                while IFS= read -r item; do
                    if [[ -n "$item" ]]; then t summary.firewall.already "$item"; printf '\n'; fi
                done < <(list_items P firewall.already)
                while IFS= read -r item; do
                    if [[ -n "$item" ]]; then t summary.firewall.gone "$item"; printf '\n'; fi
                done < <(rules_without ST P)
                if [[ "${P[firewall.enable]:-0}" == "1" ]]; then t summary.firewall.enable; printf '\n'; fi
            elif [[ "$mode" != "local" && "${E[ufw_active]:-0}" != "1" && -n "${E[foreign_firewall]:-}" ]]; then
                t summary.firewall.foreign "${E[foreign_firewall]}"
                printf '\n'
            elif [[ "$mode" != "local" ]]; then
                t summary.firewall.untouched
                printf '\n'
            fi
            if [[ "${P[fail2ban]:-0}" == "1" ]]; then t summary.fail2ban; printf '\n'; fi
            if [[ "$mode" == "vps" ]]; then t summary.bundle "$BUNDLE_DIR"; printf '\n'; fi
            left_behind ;;
    esac
    t summary.state "$STATE_FILE"
    printf '\n'
    return 0
}

left_behind() {
    # What a change of the shape leaves outside of this machine, or to certbot, one sentence per line.
    local host="${ST[access.host_name]:-}" mode="${A[access.mode]:-}"
    if [[ "$FLOW" != "access" ]]; then return 0; fi
    if [[ "${ST[access.mode]:-}" == "vps" && "$mode" != "vps" ]]; then
        t next.leftVps "$host"
        printf '\n'
    fi
    if [[ "${ST[access.mode]:-}" == "direct" && "${ST[access.certificate]:-}" == "letsencrypt" && ( "$mode" != "direct" || "${A[access.host_name]:-}" != "$host" ) ]]; then
        t uninstall.summary.letsencrypt "$host" "$host"
        printf '\n'
    fi
    return 0
}

yes_no() {
    if [[ "$1" == "1" ]]; then t label.yes; else t label.no; fi
}

addresses_list() {
    local count="${P[addresses.count]:-0}" position
    for ((position = 0; position < count; position++)); do
        printf '%s: %s\n' "$(t "address.${P[addresses.$position.kind]}")" "${P[addresses.$position.url]}"
    done
    return 0
}

warnings_text() {
    # The plan's warnings go to the top of the dialog that asks for consent: what is below the first screen may never be read.
    local count="${PLAN_WARNINGS[count]:-0}" position
    if [[ "$count" -eq 0 ]]; then return 0; fi
    t label.warning
    printf ':\n'
    for ((position = 0; position < count; position++)); do printf -- '- %s\n' "$(problem_text PLAN_WARNINGS "$position")"; done
    printf '\n%s:\n' "$(t summary.title)"
}

confirm_summary() {
    # Show the plan; a person has to say yes, an unattended run has said it by giving the file.
    local text line question warnings
    text="$(summary_lines)"
    question="$(t summary.confirm)"
    if [[ "$DRY_RUN" -eq 1 ]]; then question="$(t summary.confirm.dry)"; fi
    if [[ "$UI_MODE" == "whiptail" ]]; then
        # The dialog shows the list; the log keeps it.
        record ""
        record "$(t summary.title)"
        while IFS= read -r line; do
            if [[ -n "$line" ]]; then record "  * $line"; fi
        done <<< "$text"
        warnings="$(warnings_text)"
        report_warnings
        if ui_yesno "$(t summary.title)" "${warnings:+$warnings$'\n'}$text"$'\n\n'"$question" yes; then return 0; fi
        return 1
    fi
    emit ""
    say summary.title
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then emit "  * $line"; fi
    done <<< "$text"
    report_warnings
    if [[ "$UNATTENDED" -eq 1 ]]; then return 0; fi
    if ui_yesno "$(t summary.title)" "$question" yes; then return 0; fi
    return 1
}

begin_steps() {
    STEP_COUNT="$1"
    STEP_INDEX=0
}

do_steps() {
    local name
    for name in "$@"; do
        "$name"
    done
    return 0
}

run_steps() {
    begin_steps $#
    do_steps "$@"
}

require_consent_for_system() {
    if [[ "$PREFLIGHT_NEEDS_CONSENT" -ne 1 ]]; then return 0; fi
    if [[ "$UNATTENDED" -eq 1 ]]; then
        if [[ "${A[options.allow_unsupported_os]:-0}" == "1" ]]; then return 0; fi
        die_t error.os.consent
    fi
    ui_yesno "$(t preflight.os.title)" "$(t preflight.os.question "${E[os_name]:-?}")" no || die_t error.cancelled
    return 0
}

abort_unchanged() {
    emit ""
    say run.cancelled
    QUIET_EXIT=1
    exit 1
}

stop_for_problems() {
    emit ""
    say problems.stopped
    QUIET_EXIT=1
    exit 2
}

finish() {
    local mode="${A[access.mode]:-local}" item
    emit ""
    if [[ "$DRY_RUN" -eq 1 ]]; then
        say finish.dry
    elif [[ "${#BROKEN[@]}" -gt 0 ]]; then
        say finish.broken
        for item in "${BROKEN[@]}"; do fail label.plain "$item"; done
    elif [[ "$VPS_PENDING" -eq 1 ]]; then
        say finish.vpsPending
    else
        say "finish.$FLOW"
    fi
    case "$FLOW" in
        install|access)
            while IFS= read -r item; do
                if [[ -n "$item" ]]; then emit "  $item"; fi
            done < <(addresses_list)
            emit ""
            case "$mode" in
                direct)
                    say next.direct.dns "${A[access.host_name]}"
                    say next.direct.ports
                    if [[ "${A[access.certificate]}" == "selfsigned" ]]; then say next.direct.selfsigned; fi ;;
                vps)
                    while IFS= read -r item; do
                        say next.vps.dns "$(if [[ "$item" == *:* ]]; then printf 'AAAA'; else printf 'A'; fi)" "${A[access.host_name]}" "$item"
                    done < <(list_items A access.vps_addresses)
                    say next.vps.router "${E[lan_address]:-?}"
                    say next.vps.guide "$BUNDLE_DIR/$(t vps.guide.file)"
                    if [[ -n "$CERTIFICATE_FINGERPRINT" ]]; then say next.vps.fingerprint "$CERTIFICATE_FINGERPRINT"; fi ;;
                lan)
                    say next.lan ;;
            esac
            while IFS= read -r item; do emit "$item"; done < <(left_behind) ;;
    esac
    if [[ "$FLOW" == "install" ]]; then
        say next.scan
        say next.commands
        say next.change
    fi
    if [[ "${#WARNINGS[@]}" -gt 0 ]]; then
        emit ""
        say finish.warnings "${#WARNINGS[@]}"
        for item in "${WARNINGS[@]}"; do emit "  [!]  $item"; done
    fi
    if [[ -n "${LOG_FILE:-}" ]]; then
        emit ""
        say finish.log "$LOG_FILE"
    fi
    if [[ "${#BROKEN[@]}" -gt 0 ]]; then QUIET_EXIT=1; exit 1; fi
    # The code vps-setup.sh itself ends with when the home server does not answer yet.
    if [[ "$VPS_PENDING" -eq 1 && "$UNATTENDED" -eq 1 ]]; then QUIET_EXIT=1; exit 3; fi
    return 0
}
