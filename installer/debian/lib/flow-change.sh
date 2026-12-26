# shellcheck shell=bash
# Changing what is there: folders, access, administrators, updates, the VPS, and the status.
# Pure ASCII: translated text lives in installer/debian/lang/*.sh.

begin_maintenance() {
    # Common start of every flow that changes an existing installation.
    preflight || { emit ""; say preflight.failed; QUIET_EXIT=1; exit 2; }
    return 0
}

merge_file_answers() {
    # Unattended: what the file really gives replaces what the installation says. $1... - the sections this flow takes from the file.
    local name key given=() port="${A[options.service_port]:-}"
    declare -A file_answers=()
    read_answers_file
    while IFS= read -r name; do given+=("$name"); done < <(list_items R given)
    take written file_answers
    for name in "${given[@]}"; do
        [[ " $* " == *" ${name%%.*} "* ]] || continue
        for key in "${!A[@]}"; do
            if [[ "$key" == "$name" || "$key" == "$name."* ]]; then unset "A[$key]"; fi
        done
        for key in "${!file_answers[@]}"; do
            if [[ "$key" == "$name" || "$key" == "$name."* ]]; then A[$key]="${file_answers[$key]}"; fi
        done
    done
    # The port is chosen once, at the installation: a change here would only move Apache away from the service.
    if [[ -n "$port" && "${A[options.service_port]:-}" != "$port" ]]; then
        EXTRA_PROBLEMS+=("$(t problem.port.fixed "$port" "${A[options.service_port]:-}")")
        A[options.service_port]="$port"
    fi
    return 0
}

unreadable_folders() {
    # A folder the service may not read would only show after the change, as a service that does not answer.
    local position count="${A[folders.count]:-0}" path
    for ((position = 0; position < count; position++)); do
        path="${A[folders.$position.path]}"
        if [[ -d "$SYS$path" ]] && ! folder_readable "$path"; then
            EXTRA_PROBLEMS+=("$(t problem.folder.unreadable "$path" "$SERVICE_USER" "$path")")
        fi
    done
    return 0
}

flow_folders() {
    local steps after
    FLOW="folders"
    begin_maintenance
    load_installation
    if [[ "$UNATTENDED" -eq 1 ]]; then
        merge_file_answers folders options
    else
        wizard_folders || abort_unchanged
    fi
    make_plan
    unreadable_folders
    report_problems || stop_for_problems
    assign_root_ids
    confirm_summary || abort_unchanged
    steps=(step_config_roots restart_service step_roots)
    after=()
    if [[ "${A[options.start_scan]:-1}" == "1" ]]; then after+=(start_scan); fi
    after+=(step_state step_verify)
    begin_steps $((${#steps[@]} + ${#after[@]}))
    FAILURE_HOOK="folders_rollback"
    do_steps "${steps[@]}"
    FAILURE_HOOK=""
    do_steps "${after[@]}"
    finish
}

flow_access() {
    local steps after
    FLOW="access"
    begin_maintenance
    load_installation
    if [[ "$UNATTENDED" -eq 1 ]]; then merge_file_answers access firewall options vps; fi
    while true; do
        if [[ "$UNATTENDED" -eq 0 ]]; then
            wizard_access || abort_unchanged
            wizard_firewall
            EXTRA_PROBLEMS=()
        fi
        make_plan
        if report_problems; then break; fi
        if [[ "$UNATTENDED" -eq 1 ]]; then stop_for_problems; fi
    done
    confirm_summary || abort_unchanged
    steps=(step_packages step_modules step_config_access)
    if [[ "${P[certificate.kind]:-none}" != "none" ]]; then steps+=(step_certificate); fi
    steps+=(step_firewall step_apache)
    # Until Apache has accepted the new way of access, a failure puts the configuration and the firewall back too.
    after=()
    if [[ "${P[fail2ban]:-0}" == "1" ]]; then after+=(step_fail2ban); else after+=(step_fail2ban_off); fi
    if [[ "${A[access.mode]}" == "vps" ]]; then after+=(step_bundle); fi
    after+=(step_state step_verify)
    if [[ "${A[access.mode]}" == "vps" ]]; then after+=(step_vps); fi
    begin_steps $((${#steps[@]} + ${#after[@]}))
    FAILURE_HOOK="access_rollback"
    do_steps "${steps[@]}"
    FAILURE_HOOK=""
    do_steps "${after[@]}"
    finish
}

flow_admin() {
    FLOW="admin"
    begin_maintenance
    load_installation
    if [[ "$UNATTENDED" -eq 1 ]]; then
        merge_file_answers admin
        load_admin_password
    else
        wizard_admin || abort_unchanged
    fi
    make_plan
    report_problems || stop_for_problems
    report_warnings
    run_steps step_admin
    finish
}

installed_version() {
    # The release that runs says it itself; the record knows only what this installer put there.
    local version=""
    if [[ -r "$SYS$CURRENT/pyproject.toml" ]]; then
        version="$(sed -n 's/^version = "\(.*\)".*/\1/p' "$SYS$CURRENT/pyproject.toml" | head -n 1)"
    fi
    printf '%s' "${version:-${ST[product_version]:-}}"
}

version_older() {
    # version_older A B - whether A comes before B.
    local first
    IFS= read -r first < <(printf '%s\n%s\n' "$1" "$2" | sort -V)
    [[ "$1" != "$2" && "$first" == "$1" ]]
}

flow_update() {
    local installed
    FLOW="update"
    begin_maintenance
    load_installation
    installed="$(installed_version)"
    if [[ -n "$installed" && -n "${E[version]:-}" ]] && version_older "${E[version]}" "$installed"; then
        # An older program does not know the newer database: going back is the release script's job.
        emit ""
        fail update.older "${E[version]}" "$installed" "$CURRENT/scripts/release-debian.sh --rollback"
        QUIET_EXIT=1
        exit 2
    fi
    # A clone is built in the new release, every time; a release package brings the interface built.
    if [[ "${E[has_sources]:-0}" -ne 1 && "${E[has_build]}" -ne 1 ]]; then die_t problem.plan.no_build; fi
    if [[ "$UNATTENDED" -eq 0 ]]; then
        local text
        text="$(t update.text "${installed:-$(t label.unknown)}" "${E[version]:-?}" "$THX_ROOT")"
        if [[ "${E[has_sources]:-0}" -eq 1 ]]; then text="$(t update.build "$(frontend_packs_text)")"$'\n\n'"$text"; fi
        ui_yesno "$(t update.title)" "$text" yes || abort_unchanged
    fi
    P=()
    local steps=(step_migrate_config step_database_backup)
    if [[ "${E[has_sources]:-0}" -eq 1 ]]; then
        P[build_frontend]=1
        steps+=(step_build_tools)
    fi
    steps+=(step_release)
    if database_is_ours && [[ "${A[database.name]}" == *_* ]]; then steps+=(step_database_rights); fi
    steps+=(step_units_refresh step_system_files_refresh step_bundle_refresh step_state step_verify)
    run_steps "${steps[@]}"
    step_old_database_copies
    finish
}

flow_migrate() {
    FLOW="migrate"
    begin_maintenance
    load_installation
    P=()
    run_steps step_migrate_config step_database_backup run_migrations
    step_old_database_copies
    finish
}

flow_vps() {
    FLOW="vps"
    begin_maintenance
    load_installation
    if [[ "${A[access.mode]}" != "vps" ]]; then die_t error.notVps; fi
    # A hand-made installation has no record of the home address.
    if [[ -z "${A[access.home_address]:-}" ]]; then stop_t error.vps.noHomeAddress; fi
    if [[ "$UNATTENDED" -eq 1 ]]; then
        merge_file_answers vps
    else
        ask_vps_run || abort_unchanged
    fi
    make_plan
    report_problems || stop_for_problems
    report_warnings
    run_steps step_bundle step_vps
    finish
}

ask_vps_run() {
    ui_menu "$(t vps.run.title)" "$(t vps.run.text)" ssh ssh "$(t vps.run.ssh)" manual "$(t vps.run.manual)" || return 1
    A[vps.run]="$UI_VALUE"
    if [[ "${A[vps.run]}" == "ssh" ]]; then
        ask_vps_login || return 1
    fi
    return 0
}

status_text() {
    local mode="${A[access.mode]:-local}" active
    if [[ "${E[service_active]:-0}" == "1" ]]; then active="$(t status.active)"; else active="$(t status.inactive)"; fi
    printf '%s\n' "$(t status.mode "$(t "mode.$mode")")"
    if [[ -n "${A[access.host_name]:-}" ]]; then printf '%s\n' "$(t status.host "${A[access.host_name]}")"; fi
    printf '%s\n' "$(t status.service "$SERVICE" "$active" "${A[options.service_port]:-8765}")"
    printf '%s\n' "$(t status.folders "${A[folders.count]:-0}")"
    return 0
}

show_status() {
    local line position count away
    if [[ "${E[unreadable]:-0}" -eq 1 ]]; then stop_t status.needRoot "$CONFIG_DIR"; fi
    if [[ "${E[existing]}" -ne 1 ]]; then
        say status.none "$CONFIG"
        return 0
    fi
    load_installation
    say status.title
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then emit "  $line"; fi
    done < <(status_text)
    count="${A[folders.count]:-0}"
    for ((position = 0; position < count; position++)); do
        away=""
        if [[ ! -d "$SYS${A[folders.$position.path]}" ]]; then away="  $(t status.away)"; fi
        emit "    ${A[folders.$position.id]}: ${A[folders.$position.path]}  [$(t "kind.${A[folders.$position.kind]}")]$away"
    done
    if [[ "${E[has_state]}" -ne 1 ]]; then note status.byHand; fi
    return 0
}

flow_maintain() {
    # An installation is here and no flow was named: ask what to do with it.
    ui_need_person
    load_installation
    wizard_maintain_menu || return 0
    case "$UI_VALUE" in
        folders) flow_folders ;;
        access) flow_access ;;
        admin) flow_admin ;;
        update) flow_update ;;
        migrate) flow_migrate ;;
        vps) flow_vps ;;
        rotate) flow_rotate ;;
        uninstall) flow_uninstall ;;
    esac
}
